from __future__ import annotations

import hashlib
import ipaddress
import os
import re
import threading
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlparse

from meta_research.acquisition import (
    AcquisitionBatchRequest,
    AcquisitionItemResult,
    AcquisitionPaper,
)

_MAX_PDF_BYTES = 32 * 1024 * 1024
_MIN_PDF_BYTES = 1024
_READ_CHUNK_BYTES = 65536
_DEFAULT_TIMEOUT_SECONDS = 30.0
_ARXIV_API_TIMEOUT_SECONDS = 15.0
_DEFAULT_MAX_WORKERS = 6
_USER_AGENT = "MetaResearch-AcquisitionFastPath/1.0"
_ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}

_MODERN_ARXIV_RE = re.compile(r"^(\d{4}\.\d{4,5})(v\d+)?$", re.IGNORECASE)
_LEGACY_ARXIV_RE = re.compile(r"^([a-z-]+(?:\.[a-z-]+)?/\d{7})(v\d+)?$", re.IGNORECASE)
_ARXIV_URL_RE = re.compile(
    r"^https?://(?:www\.|export\.)?arxiv\.org/(?:abs|pdf)/([^?#]+)$",
    re.IGNORECASE,
)
_KNOWN_OA_PDF_PATTERNS = (
    re.compile(r"^https://openreview\.net/pdf\?id=[A-Za-z0-9_.-]+", re.IGNORECASE),
    re.compile(r"^https://aclanthology\.org/[^?#]+\.pdf$", re.IGNORECASE),
    re.compile(r"^https://proceedings\.mlr\.press/[^?#]+\.pdf$", re.IGNORECASE),
    re.compile(r"^https://proceedings\.neurips\.cc/[^?#]+\.pdf$", re.IGNORECASE),
    re.compile(r"^https://openaccess\.thecvf\.com/[^?#]+\.pdf$", re.IGNORECASE),
    re.compile(r"^https://(?:www\.ncbi\.nlm\.nih\.gov/pmc|pmc\.ncbi\.nlm\.nih\.gov)/[^?#]+\.pdf$", re.IGNORECASE),
)
_STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "of",
        "for",
        "in",
        "on",
        "to",
        "and",
        "or",
        "with",
        "by",
        "from",
        "via",
        "using",
        "towards",
        "toward",
        "as",
        "at",
        "is",
        "are",
    }
)

UrlOpener = Callable[..., Any]


def _normalize_arxiv_id(raw: str | None) -> tuple[str, str] | None:
    """Return ``(exact_id, base_id)`` when ``raw`` is a valid arXiv identifier."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    url_match = _ARXIV_URL_RE.match(text)
    if url_match:
        text = url_match.group(1)
    text = re.sub(r"^arxiv:\s*", "", text, flags=re.IGNORECASE).strip()
    if text.lower().endswith(".pdf"):
        text = text[:-4]
    modern = _MODERN_ARXIV_RE.fullmatch(text)
    if modern:
        base = modern.group(1)
        version = (modern.group(2) or "").lower()
        return f"{base}{version}", base
    legacy = _LEGACY_ARXIV_RE.fullmatch(text)
    if legacy:
        base = legacy.group(1).lower()
        version = (legacy.group(2) or "").lower()
        return f"{base}{version}", base
    return None


def _extract_arxiv_id(paper: AcquisitionPaper) -> tuple[str, str] | None:
    """Extract ``(exact_id, base_id)`` from structured fields or source URLs."""
    for candidate in (paper.arxiv_id, paper.paper_id if paper.paper_id.lower().startswith("arxiv:") else None):
        parsed = _normalize_arxiv_id(candidate)
        if parsed is not None:
            return parsed
    for url in paper.source_urls:
        if _ARXIV_URL_RE.match(url.strip()):
            parsed = _normalize_arxiv_id(url)
            if parsed is not None:
                return parsed
    return None


def _is_public_https_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").strip().lower()
    if not host or host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "." in host
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast)


def _extract_direct_oa_pdf_url(paper: AcquisitionPaper) -> str | None:
    """Return a vetted direct HTTPS OA PDF URL, excluding loopback/HTML endpoints."""
    for raw in paper.source_urls:
        url = raw.strip()
        if not _is_public_https_url(url):
            continue
        if any(pattern.match(url) for pattern in _KNOWN_OA_PDF_PATTERNS):
            return url
        if urlparse(url).path.lower().endswith(".pdf"):
            return url
    return None


def _collapse_ws(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _content_tokens(text: str) -> set[str]:
    tokens = set(re.findall(r"[a-z0-9]+", text.lower()))
    return {tok for tok in tokens if tok not in _STOP_WORDS and len(tok) > 1}


def _is_confirmed_title_mismatch(requested_title: str, actual_title: str) -> bool:
    """Return True only when titles are clearly unrelated."""
    req_norm = _collapse_ws(requested_title).lower()
    act_norm = _collapse_ws(actual_title).lower()
    if not req_norm or not act_norm:
        return False
    if req_norm in act_norm or act_norm in req_norm:
        return False
    req_tokens = _content_tokens(req_norm)
    act_tokens = _content_tokens(act_norm)
    if len(req_tokens) < 3 or len(act_tokens) < 2:
        return False
    overlap = len(req_tokens & act_tokens) / min(len(req_tokens), len(act_tokens))
    return overlap < 0.25


def _batch_fetch_arxiv_titles(
    base_ids: Sequence[str],
    *,
    opener: UrlOpener,
    timeout: float,
) -> dict[str, str]:
    """Best-effort single Atom query mapping base arXiv ID -> canonical title."""
    unique_ids = list(dict.fromkeys(base_ids))
    if not unique_ids:
        return {}
    query = urllib.parse.urlencode(
        {"id_list": ",".join(unique_ids), "max_results": str(len(unique_ids))}
    )
    req = urllib.request.Request(
        f"https://export.arxiv.org/api/query?{query}",
        headers={"User-Agent": _USER_AGENT, "Accept": "application/atom+xml,application/xml"},
    )
    try:
        with opener(req, timeout=timeout) as resp:
            raw = resp.read(_MAX_PDF_BYTES)
        root = ET.fromstring(raw.decode("utf-8", errors="replace"))
    except Exception:
        return {}

    titles: dict[str, str] = {}
    for entry in root.findall("atom:entry", _ATOM_NS):
        id_text = _collapse_ws(entry.findtext("atom:id", default="", namespaces=_ATOM_NS))
        title_text = _collapse_ws(entry.findtext("atom:title", default="", namespaces=_ATOM_NS))
        parsed = _normalize_arxiv_id(id_text)
        if parsed is not None and title_text and title_text.lower() != "error":
            titles[parsed[1]] = title_text
    return titles


def _safe_pdf_path(target_root: Path, paper: AcquisitionPaper) -> Path:
    stem = re.sub(r"[^A-Za-z0-9]+", "_", paper.title).strip("_")[:72] or "paper"
    suffix = hashlib.sha256(paper.paper_id.encode("utf-8")).hexdigest()[:10]
    return target_root / "PDFs" / f"{stem}_{suffix}.pdf"


def _is_valid_pdf_bytes(data: bytes) -> bool:
    if len(data) < _MIN_PDF_BYTES or len(data) > _MAX_PDF_BYTES:
        return False
    if not data.startswith(b"%PDF-"):
        return False
    return b"obj" in data[:65536] or b"obj" in data[-65536:]


def _existing_valid_pdf(dest: Path, target_root: Path) -> bool:
    try:
        if not dest.exists() or dest.is_symlink() or not dest.is_file():
            return False
        resolved = dest.resolve(strict=True)
        if not resolved.is_relative_to(target_root):
            return False
        return _is_valid_pdf_bytes(resolved.read_bytes())
    except OSError:
        return False


def _download_one(
    paper: AcquisitionPaper,
    url: str,
    target_root: Path,
    *,
    opener: UrlOpener,
    timeout_seconds: float,
) -> AcquisitionItemResult | None:
    dest = _safe_pdf_path(target_root, paper)
    if _existing_valid_pdf(dest, target_root):
        return AcquisitionItemResult(
            paper_id=paper.paper_id,
            status="obtained",
            path=str(dest.resolve()),
            format="pdf",
            failure=None,
        )

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "application/pdf,application/octet-stream;q=0.9,*/*;q=0.8",
        },
    )
    chunks: list[bytes] = []
    total = 0
    try:
        with opener(req, timeout=timeout_seconds) as resp:
            status = getattr(resp, "status", 200)
            if isinstance(status, int) and status >= 400:
                return None
            while True:
                chunk = resp.read(_READ_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > _MAX_PDF_BYTES:
                    return None
                chunks.append(chunk)
    except Exception:
        return None

    content = b"".join(chunks)
    if not _is_valid_pdf_bytes(content):
        return None

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest.with_name(f"{dest.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        tmp_path.write_bytes(content)
        os.replace(tmp_path, dest)
    except OSError:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        return None

    return AcquisitionItemResult(
        paper_id=paper.paper_id,
        status="obtained",
        path=str(dest.resolve()),
        format="pdf",
        failure=None,
    )


def try_deterministic_oa_fast_path(
    request: AcquisitionBatchRequest,
    *,
    url_opener: UrlOpener | None = None,
    max_workers: int = _DEFAULT_MAX_WORKERS,
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
) -> tuple[dict[str, AcquisitionItemResult], tuple[AcquisitionPaper, ...]]:
    """Concurrently resolve unambiguous arXiv and public OA PDF targets without Codex.

    Only operates in ``oa_only`` or ``oa_then_institution``. Any transient failure,
    HTML response, institutional requirement, or title-only target is left in
    ``remaining_papers`` for normal Codex fallback.
    """
    if request.session_mode not in {"oa_only", "oa_then_institution"}:
        return {}, request.papers
    if not request.target_dir:
        return {}, request.papers

    target_root = Path(request.target_dir).resolve()
    opener = url_opener or urllib.request.urlopen

    arxiv_matches: dict[str, tuple[str, str]] = {}
    download_urls: dict[str, str] = {}
    for paper in request.papers:
        parsed_arxiv = _extract_arxiv_id(paper)
        if parsed_arxiv is not None:
            arxiv_matches[paper.paper_id] = parsed_arxiv
            download_urls[paper.paper_id] = f"https://arxiv.org/pdf/{parsed_arxiv[0]}.pdf"
            continue
        direct_url = _extract_direct_oa_pdf_url(paper)
        if direct_url is not None:
            download_urls[paper.paper_id] = direct_url

    if not download_urls:
        return {}, request.papers

    resolved: dict[str, AcquisitionItemResult] = {}
    if arxiv_matches:
        titles_by_base = _batch_fetch_arxiv_titles(
            [base_id for _, base_id in arxiv_matches.values()],
            opener=opener,
            timeout=min(timeout_seconds, _ARXIV_API_TIMEOUT_SECONDS),
        )
        for paper in request.papers:
            match = arxiv_matches.get(paper.paper_id)
            if match is None:
                continue
            exact_id, base_id = match
            actual_title = titles_by_base.get(base_id)
            if actual_title and _is_confirmed_title_mismatch(paper.title, actual_title):
                download_urls.pop(paper.paper_id, None)
                resolved[paper.paper_id] = AcquisitionItemResult(
                    paper_id=paper.paper_id,
                    status="missing",
                    path=None,
                    format=None,
                    failure={
                        "code": "metadata_mismatch",
                        "detail": (
                            f"指定 arXiv ID {exact_id} 的公开元数据与请求标题不匹配，"
                            f"实际标题为 {actual_title}。未作为正文交付。"
                        ),
                    },
                )

    jobs = [
        (paper, download_urls[paper.paper_id])
        for paper in request.papers
        if paper.paper_id in download_urls
    ]
    if jobs:
        workers = max(1, min(max_workers, len(jobs)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                (
                    paper.paper_id,
                    pool.submit(
                        _download_one,
                        paper,
                        url,
                        target_root,
                        opener=opener,
                        timeout_seconds=timeout_seconds,
                    ),
                )
                for paper, url in jobs
            ]
            for paper_id, future in futures:
                try:
                    outcome = future.result()
                except Exception:
                    outcome = None
                if outcome is not None:
                    resolved[paper_id] = outcome

    remaining = tuple(paper for paper in request.papers if paper.paper_id not in resolved)
    return resolved, remaining
