#!/usr/bin/env python3
"""State-free arXiv Atom API search and batch ID verification primitive."""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

API_URL = "https://export.arxiv.org/api/query"
SCHEMA_VERSION = "deepfetch.arxiv.v1"
USER_AGENT = "DeepFetch-arXiv/4.0"
ATOM_NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}

_MODERN_ARXIV_RE = re.compile(r"^(\d{4}\.\d{4,5})(v\d+)?$", re.IGNORECASE)
_LEGACY_ARXIV_RE = re.compile(r"^([a-z-]+(?:\.[a-z-]+)?/\d{7})(v\d+)?$", re.IGNORECASE)
_SORT_BY_MAP = {
    "relevance": "relevance",
    "submitted": "submittedDate",
    "updated": "lastUpdatedDate",
}


class ArxivError(RuntimeError):
    error_type = "arxiv_error"


class ArxivValidationError(ArxivError):
    error_type = "validation_error"


class ArxivNetworkError(ArxivError):
    error_type = "network_error"


class ArxivResponseError(ArxivError):
    error_type = "response_error"


class ArxivOutputError(ArxivError):
    error_type = "output_error"


def _clean_text(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    return re.sub(r"\s+", " ", value).strip() or None


def _normalize_arxiv_id(value: str) -> tuple[str, str]:
    text = _clean_text(value)
    if text is None:
        raise ArxivValidationError("arXiv identifier must not be empty")
    text = re.sub(
        r"^(?:arxiv:\s*|https?://(?:www\.|export\.)?arxiv\.org/(?:abs|pdf)/)",
        "",
        text,
        flags=re.IGNORECASE,
    ).split("?", 1)[0].split("#", 1)[0]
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
    raise ArxivValidationError(f"invalid arXiv identifier: {value}")


def _validate_timeout(timeout: float) -> None:
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise ArxivValidationError("timeout must be a number")
    if not 0 < timeout <= 120:
        raise ArxivValidationError("timeout must be greater than 0 and at most 120 seconds")


def _request_atom(params: Dict[str, Any], *, timeout: float) -> ET.Element:
    _validate_timeout(timeout)
    url = API_URL + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/atom+xml,application/xml", "User-Agent": USER_AGENT},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        reason = _clean_text(str(exc.reason or "request failed")) or "request failed"
        raise ArxivNetworkError(f"arXiv HTTP {exc.code}: {reason}"[:500]) from None
    except urllib.error.URLError as exc:
        raise ArxivNetworkError(f"arXiv network error: {str(exc.reason)[:400]}") from None
    except TimeoutError:
        raise ArxivNetworkError(f"arXiv request timed out after {timeout:.1f} seconds") from None
    except OSError as exc:
        raise ArxivNetworkError(f"arXiv transport error: {str(exc)[:400]}") from None
    try:
        return ET.fromstring(bytes(raw).decode("utf-8"))
    except (UnicodeDecodeError, ET.ParseError) as exc:
        raise ArxivResponseError(f"arXiv returned invalid XML: {exc}") from None


def _parse_entry(entry: ET.Element) -> Optional[Dict[str, Any]]:
    raw_id = _clean_text(entry.findtext("atom:id", default="", namespaces=ATOM_NS))
    title = _clean_text(entry.findtext("atom:title", default="", namespaces=ATOM_NS))
    if not raw_id or not title or title.lower() == "error":
        return None
    try:
        versioned_id, base_id = _normalize_arxiv_id(raw_id)
    except ArxivValidationError:
        return None
    published = _clean_text(entry.findtext("atom:published", default="", namespaces=ATOM_NS))
    year = None
    if published and len(published) >= 4 and published[:4].isdigit():
        year = int(published[:4])
    authors = [
        name
        for node in entry.findall("atom:author", ATOM_NS)
        if (name := _clean_text(node.findtext("atom:name", default="", namespaces=ATOM_NS))) is not None
    ]
    doi = _clean_text(entry.findtext("arxiv:doi", default="", namespaces=ATOM_NS))
    if doi:
        doi = doi.lower()
    abstract = _clean_text(entry.findtext("atom:summary", default="", namespaces=ATOM_NS))
    return {
        "arxiv_id": base_id,
        "versioned_id": versioned_id,
        "title": title,
        "authors": authors,
        "published": published,
        "year": year,
        "doi": doi,
        "abs_url": f"https://arxiv.org/abs/{base_id}",
        "pdf_url": f"https://arxiv.org/pdf/{base_id}.pdf",
        "abstract": abstract,
    }


def _dedupe_works(works: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for work in works:
        key = work["arxiv_id"]
        if key not in seen:
            seen.add(key)
            result.append(work)
    return result


def search_works(
    queries: Sequence[str],
    *,
    limit: int = 10,
    sort: str = "relevance",
    timeout: float = 20.0,
) -> Dict[str, Any]:
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 50:
        raise ArxivValidationError("limit must be an integer between 1 and 50")
    sort_by = _SORT_BY_MAP.get(sort)
    if sort_by is None:
        raise ArxivValidationError("sort must be relevance, submitted, or updated")
    cleaned = [q for raw in queries if (q := _clean_text(raw)) is not None]
    if not cleaned:
        raise ArxivValidationError("at least one non-empty --query is required")

    all_works: List[Dict[str, Any]] = []
    for query in cleaned:
        search_expr = query if ":" in query else f"all:{query}"
        root = _request_atom(
            {
                "search_query": search_expr,
                "start": 0,
                "max_results": limit,
                "sortBy": sort_by,
                "sortOrder": "descending",
            },
            timeout=timeout,
        )
        for entry in root.findall("atom:entry", ATOM_NS):
            parsed = _parse_entry(entry)
            if parsed is not None:
                all_works.append(parsed)
    return {
        "ok": True,
        "schema_version": SCHEMA_VERSION,
        "command": "search",
        "retrieved_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "works": _dedupe_works(all_works),
    }


def get_works(identifiers: Sequence[str], *, timeout: float = 20.0) -> Dict[str, Any]:
    if not identifiers:
        raise ArxivValidationError("at least one arXiv identifier is required")
    normalized: List[str] = []
    for raw in identifiers:
        exact_id, _ = _normalize_arxiv_id(raw)
        if exact_id not in normalized:
            normalized.append(exact_id)
    if len(normalized) > 50:
        raise ArxivValidationError("at most 50 identifiers per request")

    root = _request_atom(
        {"id_list": ",".join(normalized), "max_results": len(normalized)},
        timeout=timeout,
    )
    works = [
        parsed
        for entry in root.findall("atom:entry", ATOM_NS)
        if (parsed := _parse_entry(entry)) is not None
    ]
    return {
        "ok": True,
        "schema_version": SCHEMA_VERSION,
        "command": "get",
        "retrieved_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "works": _dedupe_works(works),
    }


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
            os.replace(tmp_path, path)
        finally:
            with contextlib.suppress(OSError):
                tmp_path.unlink(missing_ok=True)
    except OSError as exc:
        raise ArxivOutputError(f"failed to write output JSON: {exc}") from None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    search = commands.add_parser("search", help="search arXiv via Atom API")
    search.add_argument("--query", action="append", required=True)
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--sort", choices=("relevance", "submitted", "updated"), default="relevance")
    search.add_argument("--timeout", type=float, default=20.0)
    search.add_argument("--output", type=Path)

    get = commands.add_parser("get", help="batch-verify arXiv works by ID or URL")
    get.add_argument("identifiers", nargs="+")
    get.add_argument("--timeout", type=float, default=20.0)
    get.add_argument("--output", type=Path)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "search":
            result = search_works(args.query, limit=args.limit, sort=args.sort, timeout=args.timeout)
        elif args.command == "get":
            result = get_works(args.identifiers, timeout=args.timeout)
        else:
            raise ArxivValidationError("unsupported command")
        if args.output is not None:
            _atomic_write_json(args.output, result)
        else:
            json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
            sys.stdout.write("\n")
    except ArxivError as exc:
        print(
            json.dumps({"ok": False, "error": {"type": exc.error_type, "message": str(exc)}}, ensure_ascii=False),
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
