#!/usr/bin/env python3
"""Manage DeepFetch v4's public paper ledger and single-use Reader patches."""

from __future__ import annotations

import argparse
import contextlib
import copy
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple


LEDGER_SCHEMA = "deepfetch.papers.v4.1"
READER_JOB_SCHEMA = "deepfetch.reader.job.v4"
READER_PATCH_SCHEMA = "deepfetch.reader.patch.v4"
STATE_SCHEMA = "deepfetch.private.v4"
PUBLIC_OUTPUT_ROOT_ENV = "META_RESEARCH_DEEPFETCH_PUBLIC_OUTPUT_ROOT"
ALLOW_DISCOVERY_ORIGINS_ENV = "META_RESEARCH_DEEPFETCH_ALLOW_DISCOVERY_ORIGINS"


def discovery_origins_disallowed() -> bool:
    return os.environ.get(ALLOW_DISCOVERY_ORIGINS_ENV, "").strip() == "0"

INTENSITY_BUDGETS = {"low": 8, "medium": 13, "high": 20}
MAX_FULLTEXT_PAPERS = 10
SEARCH_DIMENSIONS = ("text_queries", "literature_roles", "citation_graph")
TOP_KEYS = (
    "schema_version", "topic", "run", "paper_order", "papers",
    "missing_fulltexts", "limitations",
)
TOPIC_KEYS = ("input", "interpretation", "search_concepts", "scope_notes")
RUN_KEYS = (
    "intensity", "active_search_budget_minutes", "active_search_elapsed_seconds",
    "dimensions_used", "stopping_reason",
)
PAPER_KEYS = ("identity", "metadata", "pre_understanding", "fulltext_path", "reading")
IDENTITY_KEYS = ("paper_id", "title", "doi", "arxiv_id", "openalex_id")
METADATA_KEYS = (
    "authors", "institutions", "year", "venue", "publisher", "abstract",
    "cited_by_count", "citation_count_observed_at", "source_urls",
)
PRE_KEYS = ("summary", "evidence_level", "basis", "why_included", "uncertainty")
READING_KEYS = (
    "status", "understanding_summary", "methods", "experimental_setup",
    "key_claims", "limitations", "artifacts", "credibility",
    "evidence_locators", "notes",
)
EXPERIMENT_KEYS = (
    "datasets_samples", "protocols", "baselines_controls", "metrics",
    "hardware_software",
)
ARTIFACT_TYPES = ("code", "data", "model", "project", "supplement")
CREDIBILITY_KEYS = (
    "score", "assessment_confidence", "rationale", "strengths", "concerns",
)
PATCH_KEYS = (
    "schema_version", "assignment_id", "paper_id", "expected_fulltext_sha256",
    "status", "reading", "error",
)
STATE_KEYS = ("schema_version", "fulltexts", "failures", "assignments", "frozen_paper_ids")
FULLTEXT_STATE_KEYS = ("path", "sha256", "format")
ASSIGNMENT_KEYS = (
    "assignment_id", "paper_id", "fulltext_path", "fulltext_sha256",
    "fulltext_format", "task", "paper", "status", "created_at", "consumed_at",
    "outcome", "error",
)

PRE_EVIDENCE_LEVELS = ("title_only", "citation_context", "abstract_supported")
PRE_EVIDENCE_RANK = {value: index for index, value in enumerate(PRE_EVIDENCE_LEVELS)}
PRE_BASIS_TYPES = ("title", "citation_context", "abstract", "metadata")
INTERNAL_SUPPORT = ("supported", "partially_supported", "unsupported", "unclear")
ASSESSMENT_CONFIDENCE = ("low", "medium", "high")
READER_ERRORS = ("reader_failed", "timeout", "invalid_output", "file_invalid", "paper_mismatch")
RETRYABLE_READER_ERRORS = ("reader_failed", "timeout", "invalid_output")
FULLTEXT_FORMATS = ("pdf", "html", "xml")

DOI_PREFIX_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.I)
ARXIV_PREFIX_RE = re.compile(r"^(?:https?://arxiv\.org/(?:abs|pdf)/|arxiv:\s*)", re.I)
OPENALEX_PREFIX_RE = re.compile(r"^(?:https?://openalex\.org/|openalex:\s*)", re.I)
SUMMARY_CITATION_RE = re.compile(
    r"(?:\[|`)((?:doi|arxiv|openalex):[^\]`\s]+)(?:\]|`)", re.I,
)


class PapersError(RuntimeError):
    """A user-actionable ledger error."""


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise PapersError("missing JSON file: %s" % path) from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise PapersError("invalid JSON in %s: %s" % (path, exc)) from exc


def atomic_write_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=".%s." % path.name, suffix=".tmp", dir=str(path.parent),
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)


def atomic_write_json(path: Path, value: Any) -> None:
    atomic_write_bytes(path, json_bytes(value))


@contextlib.contextmanager
def ledger_lock(out_dir: Path, *, exclusive: bool = True) -> Iterator[None]:
    private_dir = out_dir / ".deepfetch"
    private_dir.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(private_dir / "papers.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


@contextlib.contextmanager
def validation_lock(out_dir: Path) -> Iterator[None]:
    """Avoid recreating private state when validating an already-finalized run."""
    if (out_dir / ".deepfetch").exists():
        with ledger_lock(out_dir, exclusive=False):
            yield
    else:
        yield


def exact_object(value: Any, keys: Sequence[str], context: str) -> Dict[str, Any]:
    if not isinstance(value, dict):
        raise PapersError("%s must be an object" % context)
    missing = [key for key in keys if key not in value]
    extra = [key for key in value if key not in keys]
    if missing or extra:
        details = []
        if missing:
            details.append("missing: %s" % ", ".join(missing))
        if extra:
            details.append("extra: %s" % ", ".join(extra))
        raise PapersError("%s has invalid fields (%s)" % (context, "; ".join(details)))
    return value


def nullable_string(value: Any, field: str) -> Optional[str]:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise PapersError("%s must be a string or null" % field)
    return value.strip() or None


def nonempty_string(value: Any, field: str) -> str:
    normalized = nullable_string(value, field)
    if normalized is None:
        raise PapersError("%s must be a non-empty string" % field)
    return normalized


def string_list(value: Any, field: str) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise PapersError("%s must be an array" % field)
    result: List[str] = []
    for item in value:
        normalized = nonempty_string(item, "%s item" % field)
        if normalized not in result:
            result.append(normalized)
    return result


def nonnegative_integer(value: Any, field: str) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PapersError("%s must be a non-negative integer or null" % field)
    return value


def rfc3339_string(value: Any, field: str) -> Optional[str]:
    value = nullable_string(value, field)
    if value is None:
        return None
    candidate = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
    try:
        parsed = dt.datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise PapersError("%s must be an RFC 3339 timestamp" % field) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise PapersError("%s must include an RFC 3339 timezone" % field)
    return value


def normalize_year(value: Any) -> Optional[int]:
    year = nonnegative_integer(value, "metadata.year")
    if year is not None and not 1000 <= year <= 9999:
        raise PapersError("metadata.year is outside the supported range")
    return year


def normalize_title(value: Any) -> str:
    return " ".join(nonempty_string(value, "title").split())


def title_key(value: Any) -> str:
    return normalize_title(value).casefold()


def normalize_doi(value: Any) -> Optional[str]:
    value = nullable_string(value, "doi")
    if value is None:
        return None
    value = DOI_PREFIX_RE.sub("", value).rstrip(". ").lower()
    if not value.startswith("10.") or "/" not in value or any(char.isspace() for char in value):
        raise PapersError("invalid DOI: %s" % value)
    return value


def normalize_arxiv(value: Any) -> Optional[str]:
    value = nullable_string(value, "arxiv_id")
    if value is None:
        return None
    value = ARXIV_PREFIX_RE.sub("", value).removesuffix(".pdf")
    value = re.sub(r"v\d+$", "", value, flags=re.I)
    if not re.fullmatch(r"(?:\d{4}\.\d{4,5}|[A-Za-z.-]+/\d{7})", value):
        raise PapersError("invalid arXiv ID: %s" % value)
    return value.lower()


def normalize_openalex(value: Any) -> Optional[str]:
    value = nullable_string(value, "openalex_id")
    if value is None:
        return None
    value = OPENALEX_PREFIX_RE.sub("", value).upper()
    if not re.fullmatch(r"W\d+", value):
        raise PapersError("invalid OpenAlex work ID: %s" % value)
    return value


def normalize_url(value: Any, field: str) -> Optional[str]:
    value = nullable_string(value, field)
    if value is not None and not re.match(r"^https?://", value, flags=re.I):
        raise PapersError("%s must be an HTTP(S) URL or null" % field)
    return value


def merge_unique(existing: List[Any], incoming: Iterable[Any]) -> List[Any]:
    result = copy.deepcopy(existing)
    for item in incoming:
        if item not in result:
            result.append(copy.deepcopy(item))
    return result


def empty_experimental_setup() -> Dict[str, Any]:
    return {key: [] for key in EXPERIMENT_KEYS}


def empty_artifacts() -> Dict[str, Any]:
    return {key: {"reported": None, "items": []} for key in ARTIFACT_TYPES}


def empty_credibility() -> Dict[str, Any]:
    return {
        "score": None,
        "assessment_confidence": None,
        "rationale": None,
        "strengths": [],
        "concerns": [],
    }


def empty_reading() -> Dict[str, Any]:
    return {
        "status": "not_read",
        "understanding_summary": None,
        "methods": [],
        "experimental_setup": empty_experimental_setup(),
        "key_claims": [],
        "limitations": [],
        "artifacts": empty_artifacts(),
        "credibility": empty_credibility(),
        "evidence_locators": [],
        "notes": [],
    }


def new_paper(paper_id: str, title: str, *, source_schema: bool = True) -> Dict[str, Any]:
    if not source_schema:
        raise PapersError("papers.json schema_version must be %s" % LEDGER_SCHEMA)
    return {
        "identity": {
            "paper_id": paper_id,
            "title": title,
            "doi": None,
            "arxiv_id": None,
            "openalex_id": None,
        },
        "metadata": {
            "authors": [],
            "institutions": [],
            "year": None,
            "venue": None,
            "publisher": None,
            "abstract": None,
            "cited_by_count": None,
            "citation_count_observed_at": None,
            "source_urls": [],
        },
        "pre_understanding": {
            "summary": None,
            "evidence_level": "title_only",
            "basis": [],
            "why_included": None,
            "uncertainty": None,
        },
        "fulltext_path": None,
        "reading": empty_reading(),
        "paper_version": "unverified",
        "discovery_origins": [],
    }


def normalize_basis(value: Any) -> Dict[str, Any]:
    value = exact_object(value, ("type", "source", "locator"), "pre_understanding.basis item")
    if value["type"] not in PRE_BASIS_TYPES:
        raise PapersError("invalid pre-understanding basis type")
    return {
        "type": value["type"],
        "source": nonempty_string(value["source"], "basis.source"),
        "locator": nullable_string(value["locator"], "basis.locator"),
    }


INTAKE_FLAT_KEYS = {
    "paper_version", "discovery_origins",
    "paper_id", "title", "doi", "arxiv_id", "openalex_id", "authors",
    "institutions", "year", "venue", "publisher", "abstract", "cited_by_count",
    "citation_count_observed_at", "source_urls", "summary", "pre_understanding_summary",
    "evidence_level", "basis", "why_included", "uncertainty",
    "identity", "metadata", "pre_understanding",
    # Radar-only OpenAlex fields are accepted by the deterministic adapter and
    # deliberately omitted from the public ledger.
    "publication_date", "type", "is_retracted", "relevance", "matched_queries",
}


def normalized_intake(
    raw: Any, *, enforce_discovery_origins_env: bool = True
) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise PapersError("each paper intake must be an object")
    extra = sorted(set(raw) - INTAKE_FLAT_KEYS)
    if extra:
        raise PapersError("paper intake has unsupported fields: %s" % ", ".join(extra))
    identity = raw.get("identity") or {}
    metadata = raw.get("metadata") or {}
    pre = raw.get("pre_understanding") or {}
    for value, name, allowed in (
        (identity, "identity", IDENTITY_KEYS),
        (metadata, "metadata", METADATA_KEYS),
        (pre, "pre_understanding", PRE_KEYS),
    ):
        if not isinstance(value, dict):
            raise PapersError("%s intake must be an object" % name)
        unsupported = sorted(set(value) - set(allowed))
        if unsupported:
            raise PapersError("%s intake has unsupported fields: %s" % (name, ", ".join(unsupported)))

    def pick(name: str, block: Dict[str, Any], alias: Optional[str] = None) -> Any:
        if name in raw:
            return raw[name]
        if alias and alias in raw:
            return raw[alias]
        return block.get(name)

    title = normalize_title(pick("title", identity))
    version = nullable_string(raw.get("paper_version"), "paper_version") or "unverified"
    if len(version) > 128:
        raise PapersError("paper_version is too long")
    arxiv_raw = pick("arxiv_id", identity)
    embedded_version = re.search(r"(v\d+)(?:\.pdf)?$", arxiv_raw or "", flags=re.I)
    if embedded_version:
        if version != "unverified" and version != embedded_version.group(1).lower():
            raise PapersError("arxiv version conflicts with paper_version")
        version = embedded_version.group(1).lower()
    origins = raw.get("discovery_origins", [])
    if not isinstance(origins, list):
        raise PapersError("discovery_origins must be an array")
    origins = [{"receipt_ref": nonempty_string(exact_object(origin, ("receipt_ref",), "discovery origin")["receipt_ref"], "receipt_ref")} for origin in origins]
    if origins and enforce_discovery_origins_env and discovery_origins_disallowed():
        raise PapersError(
            "discovery_origins must be [] when no supplemental search sources "
            "(deepfetch_source_action) are enabled; do not put openalex/arxiv/web "
            "search strings in discovery_origins (record discovery provenance in pre_understanding.basis instead)"
        )
    evidence_level = pick("evidence_level", pre) or "title_only"
    if evidence_level not in PRE_EVIDENCE_LEVELS:
        raise PapersError("invalid pre-understanding evidence_level")
    basis_value = pick("basis", pre) or []
    if not isinstance(basis_value, list):
        raise PapersError("pre_understanding.basis must be an array")
    urls = string_list(pick("source_urls", metadata), "metadata.source_urls")
    urls = [normalize_url(url, "metadata.source_urls item") for url in urls]
    cited_by_count = nonnegative_integer(
        pick("cited_by_count", metadata), "metadata.cited_by_count",
    )
    citation_count_observed_at = rfc3339_string(
        pick("citation_count_observed_at", metadata), "metadata.citation_count_observed_at",
    )
    if (cited_by_count is None) != (citation_count_observed_at is None):
        raise PapersError("cited_by_count and citation_count_observed_at must be supplied together")
    return {
        "paper_version": version,
        "discovery_origins": origins,
        "paper_id": nullable_string(pick("paper_id", identity), "paper_id"),
        "title": title,
        "doi": normalize_doi(pick("doi", identity)),
        "arxiv_id": normalize_arxiv(pick("arxiv_id", identity)),
        "openalex_id": normalize_openalex(pick("openalex_id", identity)),
        "authors": string_list(pick("authors", metadata), "metadata.authors"),
        "institutions": string_list(pick("institutions", metadata), "metadata.institutions"),
        "year": normalize_year(pick("year", metadata)),
        "venue": nullable_string(pick("venue", metadata), "metadata.venue"),
        "publisher": nullable_string(pick("publisher", metadata), "metadata.publisher"),
        "abstract": nullable_string(pick("abstract", metadata), "metadata.abstract"),
        "cited_by_count": cited_by_count,
        "citation_count_observed_at": citation_count_observed_at,
        "source_urls": urls,
        "summary": nullable_string(
            raw.get("pre_understanding_summary", raw.get("summary", pre.get("summary"))),
            "pre_understanding.summary",
        ),
        "evidence_level": evidence_level,
        "basis": [normalize_basis(item) for item in basis_value],
        "why_included": nullable_string(
            raw.get("why_included", pre.get("why_included")),
            "pre_understanding.why_included",
        ),
        "uncertainty": nullable_string(pick("uncertainty", pre), "pre_understanding.uncertainty"),
    }


def _base_paper_id(item: Dict[str, Any]) -> str:
    base = next(("%s:%s" % (prefix, item[field]) for prefix, field in
                 (("doi", "doi"), ("arxiv", "arxiv_id"), ("openalex", "openalex_id")) if item[field]), None)
    if base is None:
        raise PapersError("new paper records require a verified scholarly identifier; keep title-only or web leads outside the paper ledger")
    return base


def generated_paper_id(
    item: Dict[str, Any],
    *,
    source_schema: bool = True,
    ledger: Optional[Dict[str, Any]] = None,
) -> str:
    if not source_schema:
        raise PapersError("papers.json schema_version must be %s" % LEDGER_SCHEMA)
    base = _base_paper_id(item)
    if not isinstance(ledger, dict):
        return base
    papers = ledger.get("papers")
    if not isinstance(papers, dict) or base not in papers:
        return base
    version_index = 2
    while ("%s@v%d" % (base, version_index)) in papers:
        version_index += 1
    return "%s@v%d" % (base, version_index)


def find_existing_id(ledger: Dict[str, Any], item: Dict[str, Any]) -> Optional[str]:
    matches = set()
    if item["paper_id"] is not None:
        if item["paper_id"] not in ledger["papers"]:
            raise PapersError("paper_id may select an existing record but cannot create one")
        matches.add(item["paper_id"])
    for paper_id, paper in ledger["papers"].items():
        identity = paper["identity"]
        if paper["paper_version"] != item["paper_version"]:
            continue
        if item["doi"] and identity["doi"] == item["doi"]:
            matches.add(paper_id)
        if item["arxiv_id"] and identity["arxiv_id"] == item["arxiv_id"]:
            matches.add(paper_id)
        if item["openalex_id"] and identity["openalex_id"] == item["openalex_id"]:
            matches.add(paper_id)
    if len(matches) > 1:
        raise PapersError("paper identifiers resolve to multiple existing records")
    if not matches:
        return None
    paper_id = next(iter(matches))
    existing = ledger["papers"][paper_id]["identity"]
    if ledger["papers"][paper_id]["paper_version"] != item["paper_version"]:
        raise PapersError("paper_version conflicts with the selected existing paper")
    for field, label in (("doi", "DOI"), ("arxiv_id", "arXiv ID"), ("openalex_id", "OpenAlex ID")):
        if item[field] and existing[field] and item[field] != existing[field]:
            raise PapersError("%s conflicts with the selected existing paper" % label)
    return paper_id


def merge_intake(paper: Dict[str, Any], item: Dict[str, Any]) -> None:
    identity = paper["identity"]
    metadata = paper["metadata"]
    pre = paper["pre_understanding"]
    if "paper_version" in paper:
        paper["paper_version"] = item["paper_version"]
        paper["discovery_origins"] = merge_unique(paper["discovery_origins"], item["discovery_origins"])
    for field in ("doi", "arxiv_id", "openalex_id"):
        if item[field] is not None:
            identity[field] = item[field]
    for field in ("authors", "institutions", "source_urls"):
        metadata[field] = merge_unique(metadata[field], item[field])
    for field in (
        "year", "venue", "publisher", "abstract", "cited_by_count",
        "citation_count_observed_at",
    ):
        if item[field] is not None:
            metadata[field] = item[field]
    incoming_rank = PRE_EVIDENCE_RANK[item["evidence_level"]]
    current_rank = PRE_EVIDENCE_RANK[pre["evidence_level"]]
    if incoming_rank >= current_rank:
        for field in ("summary", "uncertainty"):
            if item[field] is not None:
                pre[field] = item[field]
    if incoming_rank > current_rank:
        pre["evidence_level"] = item["evidence_level"]
    if item["why_included"] is not None:
        pre["why_included"] = item["why_included"]
    pre["basis"] = merge_unique(pre["basis"], item["basis"])


def empty_state() -> Dict[str, Any]:
    return {"schema_version": STATE_SCHEMA, "fulltexts": {}, "failures": [], "assignments": {}, "frozen_paper_ids": None}


def validate_state_shape(value: Any) -> Dict[str, Any]:
    value = exact_object(value, STATE_KEYS, "private state")
    if value["schema_version"] != STATE_SCHEMA:
        raise PapersError("private state schema_version must be %s" % STATE_SCHEMA)
    if not isinstance(value["fulltexts"], dict) or not isinstance(value["assignments"], dict):
        raise PapersError("private fulltexts and assignments must be objects")
    if not isinstance(value["failures"], list):
        raise PapersError("private failures must be an array")
    if value["frozen_paper_ids"] is not None:
        string_list(value["frozen_paper_ids"], "frozen_paper_ids")
    for paper_id, record in value["fulltexts"].items():
        nonempty_string(paper_id, "private fulltext paper_id")
        record = exact_object(record, FULLTEXT_STATE_KEYS, "private fulltext record")
        nonempty_string(record["path"], "private fulltext path")
        if not re.fullmatch(r"[0-9a-f]{64}", nonempty_string(record["sha256"], "private SHA-256")):
            raise PapersError("invalid private fulltext SHA-256")
        if record["format"] not in FULLTEXT_FORMATS:
            raise PapersError("invalid private fulltext format")
    for failure in value["failures"]:
        failure = exact_object(failure, ("paper_id", "code", "detail", "recorded_at"), "private failure")
        for field in failure:
            nonempty_string(failure[field], "private failure.%s" % field)
    for assignment_id, assignment in value["assignments"].items():
        assignment = exact_object(assignment, ASSIGNMENT_KEYS, "private Reader assignment")
        if assignment["assignment_id"] != assignment_id:
            raise PapersError("private Reader assignment key mismatch")
        for field in (
            "assignment_id", "paper_id", "fulltext_path", "fulltext_sha256",
            "fulltext_format", "task", "created_at",
        ):
            nonempty_string(assignment[field], "assignment.%s" % field)
        if not re.fullmatch(r"[0-9a-f]{64}", assignment["fulltext_sha256"]):
            raise PapersError("invalid assignment SHA-256")
        if assignment["fulltext_format"] not in FULLTEXT_FORMATS:
            raise PapersError("invalid assignment fulltext format")
        if assignment["status"] not in ("pending", "consumed"):
            raise PapersError("invalid assignment status")
        if not isinstance(assignment["paper"], dict):
            raise PapersError("assignment.paper must be an object")
        nullable_string(assignment["consumed_at"], "assignment.consumed_at")
        if assignment["outcome"] not in (None, "success", "failure", "superseded"):
            raise PapersError("invalid assignment outcome")
        if assignment["error"] is not None:
            error = exact_object(assignment["error"], ("type", "detail"), "assignment.error")
            if error["type"] not in READER_ERRORS:
                raise PapersError("invalid assignment error type")
            nonempty_string(error["detail"], "assignment.error.detail")
        if assignment["status"] == "pending" and any(
            assignment[field] is not None for field in ("consumed_at", "outcome", "error")
        ):
            raise PapersError("pending assignment cannot have terminal fields")
        if assignment["status"] == "consumed" and assignment["consumed_at"] is None:
            raise PapersError("consumed assignment requires consumed_at")
    return value


def load_state(out_dir: Path, *, allow_missing: bool = True) -> Dict[str, Any]:
    path = out_dir / ".deepfetch" / "state.json"
    if not path.exists() and allow_missing:
        return empty_state()
    return validate_state_shape(read_json(path))


def save_state(out_dir: Path, state: Dict[str, Any]) -> None:
    validate_state_shape(state)
    atomic_write_json(out_dir / ".deepfetch" / "state.json", state)


def load_ledger(out_dir: Path) -> Dict[str, Any]:
    value = read_json(out_dir / "papers.json")
    if not isinstance(value, dict) or value.get("schema_version") != LEDGER_SCHEMA:
        raise PapersError("papers.json schema_version must be %s" % LEDGER_SCHEMA)
    return value


def derive_missing(ledger: Dict[str, Any]) -> List[str]:
    try:
        return [
            paper_id for paper_id in ledger["paper_order"]
            if ledger["papers"][paper_id]["fulltext_path"] is None
        ]
    except (KeyError, TypeError) as exc:
        raise PapersError("cannot derive missing_fulltexts from malformed ledger") from exc


def refresh_missing(ledger: Dict[str, Any]) -> None:
    ledger["missing_fulltexts"] = derive_missing(ledger)


def registered_fulltext_ids(ledger: Dict[str, Any]) -> List[str]:
    try:
        return [
            paper_id for paper_id in ledger["paper_order"]
            if ledger["papers"][paper_id]["fulltext_path"] is not None
        ]
    except (KeyError, TypeError) as exc:
        raise PapersError("cannot count registered full texts in malformed ledger") from exc


def reader_admitted_ids(state: Dict[str, Any]) -> set[str]:
    return {assignment["paper_id"] for assignment in state["assignments"].values()}


def resolve_paper_id(
    ledger: Dict[str, Any], *, paper_id: Optional[str], title: Optional[str],
) -> str:
    if bool(paper_id) == bool(title):
        raise PapersError("provide exactly one of --paper-id or --title")
    if paper_id:
        if paper_id not in ledger["papers"]:
            raise PapersError("unknown paper_id: %s" % paper_id)
        return paper_id
    wanted = title_key(title)
    matches = [
        candidate for candidate, paper in ledger["papers"].items()
        if title_key(paper["identity"]["title"]) == wanted
    ]
    if len(matches) != 1:
        raise PapersError("title must identify exactly one paper")
    return matches[0]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def inspect_fulltext(path: Path) -> str:
    if not path.is_file():
        raise PapersError("full text is not a regular file: %s" % path)
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        with path.open("rb") as handle:
            if not handle.read(5).startswith(b"%PDF-"):
                raise PapersError("file extension is PDF but content is not PDF")
        return "pdf"
    if suffix in (".html", ".htm"):
        head = path.read_bytes()[:65536].decode("utf-8", errors="ignore").lower()
        if not re.search(r"<!doctype\s+html|<html(?:\s|>)|<head(?:\s|>)|<body(?:\s|>)", head):
            raise PapersError("file extension is HTML but content is not recognizable HTML")
        return "html"
    if suffix == ".xml":
        try:
            ET.parse(str(path))
        except (OSError, ET.ParseError) as exc:
            raise PapersError("invalid XML full text: %s" % exc) from exc
        return "xml"
    raise PapersError("full text must be PDF, HTML, HTM, or XML")


def safe_stem(value: str) -> str:
    readable = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-._")[:40]
    return readable or "paper"


def safe_public_fulltext(out_dir: Path, value: Any) -> Optional[Path]:
    if not isinstance(value, str) or not value:
        return None
    relative = Path(value)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts or relative.parts[0] != "fulltext":
        return None
    resolved = (out_dir / relative).resolve()
    try:
        resolved.relative_to((out_dir / "fulltext").resolve())
    except ValueError:
        return None
    return resolved


def atomic_copy(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=".%s." % destination.name, suffix=".tmp", dir=str(destination.parent),
    )
    os.close(descriptor)
    try:
        shutil.copyfile(str(source), temporary)
        if sha256_file(source) != sha256_file(Path(temporary)):
            raise PapersError("copied full text failed SHA-256 verification")
        os.replace(temporary, destination)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)


def digest_from_public_filename(path: Path) -> Optional[str]:
    match = re.search(r"-([0-9a-f]{64})\.(?:pdf|html|xml)$", path.name)
    return match.group(1) if match else None


def credential_free_detail(value: Any) -> str:
    value = nonempty_string(value, "error detail")
    value = " ".join(value.split())
    value = re.sub(
        r"(?i)\b(password|passwd|token|cookie|authorization|api[_-]?key|secret)\b\s*[:=]\s*\S+",
        r"\1=[redacted]", value,
    )
    value = re.sub(r"(?i)\bbearer\s+\S+", "Bearer [redacted]", value)
    value = re.sub(r"(?i)(https?://)[^/@\s:]+:[^/@\s]+@", r"\1[redacted]@", value)
    return value[:500] or "No credential-free detail was available."


def failed_reading(error_type: str, detail: str) -> Dict[str, Any]:
    reading = empty_reading()
    reading["status"] = "failed"
    reading["notes"] = ["%s: %s" % (error_type, credential_free_detail(detail))]
    return reading


def resolve_out_dir(cli_out_dir: Optional[str]) -> Path:
    raw_env = (os.environ.get(PUBLIC_OUTPUT_ROOT_ENV) or "").strip()
    if raw_env:
        expected = Path(raw_env).resolve()
        if cli_out_dir is None or not str(cli_out_dir).strip():
            return expected
        provided = Path(cli_out_dir).resolve()
        if provided != expected:
            raise PapersError(
                "--out-dir (%s) does not match host-bound %s (%s); omit --out-dir or pass the exact public_output_root path"
                % (provided, PUBLIC_OUTPUT_ROOT_ENV, expected)
            )
        return expected
    if cli_out_dir is None or not str(cli_out_dir).strip():
        raise PapersError("--out-dir is required when %s is not set" % PUBLIC_OUTPUT_ROOT_ENV)
    return Path(cli_out_dir).resolve()


def output(value: Any) -> None:
    json.dump(value, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


def command_init(args: argparse.Namespace) -> None:
    out_dir = resolve_out_dir(args.out_dir)
    if args.topic_file:
        try:
            topic_input = Path(args.topic_file).read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise PapersError("could not read --topic-file as UTF-8: %s" % exc) from exc
        topic_input = nonempty_string(topic_input, "topic.input")
    else:
        topic_input = nonempty_string(args.topic, "topic.input")
    if out_dir.joinpath("papers.json").exists():
        raise PapersError("papers.json already exists; use a fresh output directory")
    intensity = args.intensity
    ledger = {
        "schema_version": LEDGER_SCHEMA,
        "topic": {
            "input": topic_input,
            "interpretation": nullable_string(args.interpretation, "topic.interpretation"),
            "search_concepts": string_list(args.concepts, "topic.search_concepts"),
            "scope_notes": string_list(args.scope_notes, "topic.scope_notes"),
        },
        "run": {
            "intensity": intensity,
            "active_search_budget_minutes": INTENSITY_BUDGETS[intensity],
            "active_search_elapsed_seconds": 0,
            "dimensions_used": [],
            "stopping_reason": None,
        },
        "paper_order": [],
        "papers": {},
        "missing_fulltexts": [],
        "limitations": [],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    with ledger_lock(out_dir):
        (out_dir / "fulltext").mkdir(parents=True, exist_ok=True)
        atomic_write_json(out_dir / "papers.json", ledger)
        save_state(out_dir, empty_state())
    output({"papers_path": str(out_dir / "papers.json"), "intensity": intensity, "budget_minutes": INTENSITY_BUDGETS[intensity]})


def command_update_run(args: argparse.Namespace) -> None:
    out_dir = resolve_out_dir(args.out_dir)
    if args.elapsed is None and not args.dimensions and args.stopping_reason is None:
        raise PapersError("provide --elapsed, --dimension, or --stopping-reason")
    with ledger_lock(out_dir):
        ledger = load_ledger(out_dir)
        state = load_state(out_dir)
        run = ledger.get("run")
        exact_object(run, RUN_KEYS, "run")
        if args.elapsed is not None:
            if args.elapsed < run["active_search_elapsed_seconds"]:
                raise PapersError("active search elapsed time cannot decrease")
            run["active_search_elapsed_seconds"] = args.elapsed
        run["dimensions_used"] = merge_unique(run["dimensions_used"], args.dimensions)
        if args.stopping_reason is not None:
            run["stopping_reason"] = nonempty_string(args.stopping_reason, "run.stopping_reason")
        freezing = run["stopping_reason"] is not None
        if args.freeze_paper_ids and not freezing:
            raise PapersError("freeze targets only when stopping discovery")
        if freezing:
            targets = set(args.freeze_paper_ids) | set(registered_fulltext_ids(ledger)) | reader_admitted_ids(state)
            if targets - set(ledger["papers"]):
                raise PapersError("frozen target must already be in the ledger")
            if state["frozen_paper_ids"] is None:
                state["frozen_paper_ids"] = sorted(targets)
            elif targets - set(state["frozen_paper_ids"]):
                raise PapersError("discovery is stopped; frozen targets cannot expand")
        save_state(out_dir, state)
        atomic_write_json(out_dir / "papers.json", ledger)
    output(run)


def load_upsert_payload(source: str) -> Tuple[List[Any], List[str]]:
    if source == "-":
        try:
            payload = json.load(sys.stdin)
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise PapersError("invalid JSON on stdin: %s" % exc) from exc
    else:
        payload = read_json(Path(source))
    if isinstance(payload, list):
        return payload, []
    if (
        isinstance(payload, dict)
        and payload.get("schema_version") == "deepfetch.openalex.v4"
        and payload.get("operation") in ("search", "get")
    ):
        works = payload.get("works")
        if not isinstance(works, list):
            raise PapersError("OpenAlex intake works must be an array")
        return works, []
    if isinstance(payload, dict) and ("papers" in payload or "limitations" in payload):
        extra = sorted(set(payload) - {"papers", "limitations"})
        if extra:
            raise PapersError("upsert envelope has unsupported fields: %s" % ", ".join(extra))
        papers = payload.get("papers", [])
        if not isinstance(papers, list):
            raise PapersError("upsert papers must be an array")
        return papers, string_list(payload.get("limitations"), "limitations")
    if isinstance(payload, dict):
        return [payload], []
    raise PapersError("upsert input must be a paper, an array, or {papers, limitations}")


def command_upsert(args: argparse.Namespace) -> None:
    out_dir = resolve_out_dir(args.out_dir)
    items, limitations = load_upsert_payload(args.input)
    with ledger_lock(out_dir):
        ledger = load_ledger(out_dir)
        state = load_state(out_dir)
        changed = []
        for raw in items:
            item = normalized_intake(raw)
            paper_id = find_existing_id(ledger, item)
            if paper_id is None:
                if state["frozen_paper_ids"] is not None:
                    raise PapersError("discovery is stopped; cannot add new candidates")
                paper_id = generated_paper_id(item, ledger=ledger)
                if paper_id in ledger["papers"]:
                    raise PapersError("paper_id collision")
                ledger["papers"][paper_id] = new_paper(paper_id, item["title"])
                ledger["paper_order"].append(paper_id)
            merge_intake(ledger["papers"][paper_id], item)
            merged_paper = ledger["papers"][paper_id]
            if (
                merged_paper["pre_understanding"]["evidence_level"] == "abstract_supported"
                and not merged_paper["metadata"]["abstract"]
            ):
                raise PapersError(
                    "%s: pre_understanding.evidence_level=abstract_supported requires a non-empty metadata.abstract "
                    "(provide abstract or set evidence_level to title_only/citation_context)"
                    % paper_id
                )
            if paper_id not in changed:
                changed.append(paper_id)
        ledger["limitations"] = merge_unique(ledger["limitations"], limitations)
        refresh_missing(ledger)
        atomic_write_json(out_dir / "papers.json", ledger)
    output({"upserted": changed, "paper_count": len(ledger["paper_order"])})


def command_register_fulltext(args: argparse.Namespace) -> None:
    out_dir = resolve_out_dir(args.out_dir)
    source = Path(args.file).resolve()
    fulltext_format = inspect_fulltext(source)
    digest = sha256_file(source)
    suffix = "html" if fulltext_format == "html" else fulltext_format
    with ledger_lock(out_dir):
        ledger = load_ledger(out_dir)
        state = load_state(out_dir)
        paper_id = resolve_paper_id(ledger, paper_id=args.paper_id, title=args.title)
        if state["frozen_paper_ids"] is not None and paper_id not in state["frozen_paper_ids"]:
            raise PapersError("discovery is stopped; only frozen targets may be drained")
        already_registered = ledger["papers"][paper_id]["fulltext_path"] is not None
        if not already_registered and len(registered_fulltext_ids(ledger)) >= MAX_FULLTEXT_PAPERS:
            raise PapersError(
                "full-text reading limit of %d papers reached; keep additional papers as metadata placeholders"
                % MAX_FULLTEXT_PAPERS
            )
        admitted = reader_admitted_ids(state)
        if paper_id not in admitted and len(admitted) >= MAX_FULLTEXT_PAPERS:
            raise PapersError(
                "Reader admission limit of %d distinct papers reached; retry an admitted paper or keep this paper as a placeholder"
                % MAX_FULLTEXT_PAPERS
            )
        destination = out_dir / "fulltext" / ("%s-%s.%s" % (safe_stem(paper_id), digest, suffix))
        if destination.exists():
            if not destination.is_file() or sha256_file(destination) != digest:
                raise PapersError("fulltext destination has conflicting content")
        elif source != destination:
            atomic_copy(source, destination)
        relative = destination.relative_to(out_dir).as_posix()
        previous = ledger["papers"][paper_id]["fulltext_path"]
        previous_state = state["fulltexts"].get(paper_id)
        changed = previous_state is None or previous_state.get("sha256") != digest
        ledger["papers"][paper_id]["fulltext_path"] = relative
        if changed:
            ledger["papers"][paper_id]["reading"] = empty_reading()
            for assignment in state["assignments"].values():
                if assignment["paper_id"] == paper_id and assignment["status"] == "pending":
                    assignment["status"] = "consumed"
                    assignment["consumed_at"] = now_iso()
                    assignment["outcome"] = "superseded"
        state["fulltexts"][paper_id] = {"path": relative, "sha256": digest, "format": fulltext_format}
        refresh_missing(ledger)
        atomic_write_json(out_dir / "papers.json", ledger)
        save_state(out_dir, state)
        if previous and previous != relative:
            old = safe_public_fulltext(out_dir, previous)
            if old is not None and old != destination:
                with contextlib.suppress(FileNotFoundError):
                    old.unlink()
    output({"paper_id": paper_id, "fulltext_path": relative, "sha256": digest, "reading_reset": changed})


def command_record_failure(args: argparse.Namespace) -> None:
    out_dir = resolve_out_dir(args.out_dir)
    detail = credential_free_detail(args.detail)
    code = nonempty_string(args.code, "failure code")
    with ledger_lock(out_dir):
        ledger = load_ledger(out_dir)
        state = load_state(out_dir)
        paper_id = resolve_paper_id(ledger, paper_id=args.paper_id, title=args.title)
        failure = {"paper_id": paper_id, "code": code, "detail": detail, "recorded_at": now_iso()}
        state["failures"].append(failure)
        if args.material_limitation is not None:
            limitation = nonempty_string(args.material_limitation, "material limitation")
            ledger["limitations"] = merge_unique(ledger["limitations"], [limitation])
            atomic_write_json(out_dir / "papers.json", ledger)
        save_state(out_dir, state)
    output({"paper_id": paper_id, "recorded": True, "material_limitation_added": args.material_limitation is not None})


def reader_patch_template(assignment_id: str, paper_id: str, digest: str) -> Dict[str, Any]:
    reading = {
        "status": "complete",
        "understanding_summary": None,
        "methods": [],
        "key_claims": [],
        "limitations": [],
        "credibility": empty_credibility(),
        "evidence_locators": [],
    }
    return {
        "schema_version": READER_PATCH_SCHEMA,
        "assignment_id": assignment_id,
        "paper_id": paper_id,
        "expected_fulltext_sha256": digest,
        "status": "success",
        "reading": reading,
        "error": None,
    }


def pending_assignment(state: Dict[str, Any], paper_id: str, digest: str) -> Optional[Dict[str, Any]]:
    for assignment in state["assignments"].values():
        if assignment["status"] == "pending" and assignment["paper_id"] == paper_id and assignment["fulltext_sha256"] == digest:
            return assignment
    return None


def build_reader_job(assignment: Dict[str, Any], out_dir: Path) -> Dict[str, Any]:
    reading_contract = Path(__file__).resolve().parents[1] / "references" / "papers-json.md"
    return {
        "schema_version": READER_JOB_SCHEMA,
        "assignment_id": assignment["assignment_id"],
        "paper_id": assignment["paper_id"],
        "task": assignment["task"],
        "paper": copy.deepcopy(assignment["paper"]),
        "fulltext": {
            "path": str((out_dir / assignment["fulltext_path"]).resolve()),
            "sha256": assignment["fulltext_sha256"],
            "format": assignment["fulltext_format"],
        },
        "reading_contract_path": str(reading_contract),
        "instructions": (
            "先完整读取 reading_contract_path 的阅读部分，再只读本任务分配的论文全文。"
            "仅填写全文实际支持的核心字段（understanding_summary: string 必填；methods: string[]；"
            "key_claims: object[]；limitations: object[]；credibility: object 必填含 rationale；"
            "evidence_locators: object[]）；experimental_setup、artifacts、notes 为按需可选字段，"
            "仅在论文确有与本任务直接相关的关键实验设定或可复用制品时选填，省略即可、严禁凑数。"
            "提交前可用 papers.py apply-reader --result <patch.json> --dry-run 自检格式。"
            "说明按任务指定的 zh/en 偏好直接撰写；未指定时使用任务输入语言。"
            "原文、引用与协议标识保持原貌。"
        ),
        "patch_template": reader_patch_template(
            assignment["assignment_id"], assignment["paper_id"], assignment["fulltext_sha256"],
        ),
    }


def command_prepare_readers(args: argparse.Namespace) -> None:
    out_dir = resolve_out_dir(args.out_dir)
    task = nonempty_string(args.task, "Reader task")
    jobs_dir = Path(args.jobs_dir).resolve() if args.jobs_dir else out_dir / ".deepfetch" / "reader-jobs"
    with ledger_lock(out_dir):
        ledger = load_ledger(out_dir)
        state = load_state(out_dir)
        registered = registered_fulltext_ids(ledger)
        if len(registered) > MAX_FULLTEXT_PAPERS:
            raise PapersError(
                "registered full texts exceed the limit of %d papers" % MAX_FULLTEXT_PAPERS
            )
        admitted = reader_admitted_ids(state)
        candidates = {
            paper_id for paper_id in registered
            if ledger["papers"][paper_id]["reading"]["status"] != "complete"
        }
        if len(admitted | candidates) > MAX_FULLTEXT_PAPERS:
            raise PapersError(
                "Reader admission would exceed the limit of %d distinct papers"
                % MAX_FULLTEXT_PAPERS
            )
        jobs = []
        for paper_id in ledger["paper_order"]:
            paper = ledger["papers"][paper_id]
            relative = paper["fulltext_path"]
            if relative is None or paper["reading"]["status"] == "complete":
                continue
            path = safe_public_fulltext(out_dir, relative)
            if path is None or not path.is_file():
                raise PapersError("registered full text is missing for %s" % paper_id)
            fulltext_format = inspect_fulltext(path)
            digest = sha256_file(path)
            filename_digest = digest_from_public_filename(path)
            if filename_digest != digest:
                raise PapersError("registered fulltext filename/hash mismatch for %s" % paper_id)
            record = state["fulltexts"].get(paper_id)
            if record is not None and record != {"path": relative, "sha256": digest, "format": fulltext_format}:
                raise PapersError("private fulltext state disagrees with the registered file")
            state["fulltexts"][paper_id] = {"path": relative, "sha256": digest, "format": fulltext_format}
            assignment = pending_assignment(state, paper_id, digest)
            if assignment is None:
                assignment_id = "reader-%s" % uuid.uuid4().hex
                assignment = {
                    "assignment_id": assignment_id,
                    "paper_id": paper_id,
                    "fulltext_path": relative,
                    "fulltext_sha256": digest,
                    "fulltext_format": fulltext_format,
                    "task": task,
                    "paper": copy.deepcopy(paper),
                    "status": "pending",
                    "created_at": now_iso(),
                    "consumed_at": None,
                    "outcome": None,
                    "error": None,
                }
                state["assignments"][assignment_id] = assignment
            jobs.append(build_reader_job(assignment, out_dir))
        save_state(out_dir, state)
        jobs_dir.mkdir(parents=True, exist_ok=True)
        paths = []
        for job in jobs:
            path = jobs_dir / (job["assignment_id"] + ".json")
            atomic_write_json(path, job)
            paths.append(str(path))
    output({"job_count": len(paths), "jobs": paths})


_TEXT_LABEL_KEYS = ("name", "title", "label", "method", "metric", "dataset", "baseline", "key", "topic")
_TEXT_DETAIL_KEYS = ("description", "detail", "summary", "value", "rationale", "text", "content", "note", "notes")


def _scalar_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, bool):
        raise ValueError("unsupported boolean value")
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        parts: List[str] = []
        for item in value:
            if item is None:
                continue
            if isinstance(item, (list, dict)):
                raise ValueError("nested non-scalar list item")
            rendered = _scalar_text(item)
            if rendered is not None:
                parts.append(rendered)
        return ", ".join(parts) or None
    raise ValueError("nested object is not supported")


def _flatten_text_item(item: Any, field: str, *, allow_dict: bool) -> str:
    if isinstance(item, str):
        normalized = item.strip()
        if not normalized:
            raise PapersError("%s must be a non-empty string" % field)
        return normalized
    if allow_dict and isinstance(item, dict):
        pairs: List[Tuple[str, str]] = []
        for raw_key, raw_value in item.items():
            if not isinstance(raw_key, str) or not raw_key.strip():
                raise PapersError("%s object has invalid key" % field)
            try:
                rendered = _scalar_text(raw_value)
            except ValueError as exc:
                raise PapersError("%s.%s: %s" % (field, raw_key, exc)) from exc
            if rendered is not None:
                pairs.append((raw_key.strip(), rendered))
        if not pairs:
            raise PapersError("%s object must not be empty" % field)
        pair_map = {key: val for key, val in pairs}
        head_key = next((key for key in _TEXT_LABEL_KEYS if key in pair_map), None)
        body_key = next((key for key in _TEXT_DETAIL_KEYS if key in pair_map and key != head_key), None)
        if head_key is not None and body_key is not None:
            base = "%s：%s" % (pair_map[head_key], pair_map[body_key])
            extras = ["%s：%s" % (key, val) for key, val in pairs if key not in {head_key, body_key}]
        elif head_key is not None:
            base = pair_map[head_key]
            extras = ["%s：%s" % (key, val) for key, val in pairs if key != head_key]
        elif body_key is not None:
            base = pair_map[body_key]
            extras = ["%s：%s" % (key, val) for key, val in pairs if key != body_key]
        else:
            base = "；".join("%s：%s" % (key, val) for key, val in pairs)
            extras = []
        if extras:
            base = "%s（%s）" % (base, "；".join(extras))
        return base
    raise PapersError("%s must be a non-empty string" % field)


def _coerced_text_list_collect(
    value: Any,
    field: str,
    errors: List[str],
    *,
    allow_dict: bool,
) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        errors.append("%s must be an array" % field)
        return []
    result: List[str] = []
    for index, item in enumerate(value):
        try:
            normalized = _flatten_text_item(item, "%s[%d]" % (field, index), allow_dict=allow_dict)
        except PapersError as exc:
            errors.append(str(exc))
            continue
        if normalized not in result:
            result.append(normalized)
    return result


def _locator_refs_collect(
    value: Any,
    field: str,
    known: set,
    errors: List[str],
    *,
    required: bool = False,
) -> List[str]:
    try:
        refs = string_list(value, field)
    except PapersError as exc:
        errors.append(str(exc))
        return []
    if required and not refs:
        errors.append("%s must contain at least one locator" % field)
        return []
    unknown = [ref for ref in refs if ref not in known]
    if unknown:
        errors.append("%s contains unknown locators: %s" % (field, ", ".join(unknown)))
    return refs


def _validate_locator_collect(
    value: Any,
    index: int,
    errors: List[str],
    *,
    strict: bool,
) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    context = "evidence_locators[%d]" % index
    if not isinstance(value, dict):
        errors.append("%s must be an object" % context)
        return None, None
    allowed = ("id", "page", "section", "element", "description")
    required_keys = allowed if strict else ("id", "description")
    missing = [key for key in required_keys if key not in value]
    extra = [key for key in value if key not in allowed]
    if missing or extra:
        details = []
        if missing:
            details.append("missing: %s" % ", ".join(missing))
        if extra:
            details.append("extra: %s" % ", ".join(extra))
        errors.append("%s has invalid fields (%s)" % (context, "; ".join(details)))

    locator_id: Optional[str] = None
    if "id" in value:
        try:
            candidate_id = nonempty_string(value["id"], "%s.id" % context)
        except PapersError as exc:
            errors.append(str(exc))
        else:
            if not re.fullmatch(r"loc-[A-Za-z0-9._-]+", candidate_id):
                errors.append("%s.id must start with loc-" % context)
            else:
                locator_id = candidate_id

    page = value.get("page")
    if isinstance(page, bool) or not (page is None or isinstance(page, (str, int))):
        errors.append("%s.page must be a string, integer, or null" % context)
    elif isinstance(page, str):
        try:
            page = nonempty_string(page, "%s.page" % context)
        except PapersError as exc:
            errors.append(str(exc))

    section: Optional[str] = None
    try:
        section = nullable_string(value.get("section"), "%s.section" % context)
    except PapersError as exc:
        errors.append(str(exc))

    element: Optional[str] = None
    try:
        element = nullable_string(value.get("element"), "%s.element" % context)
    except PapersError as exc:
        errors.append(str(exc))

    description: Optional[str] = None
    if "description" in value:
        try:
            description = nonempty_string(value["description"], "%s.description" % context)
        except PapersError as exc:
            errors.append(str(exc))

    if missing or extra or locator_id is None or description is None:
        return locator_id, None
    return locator_id, {
        "id": locator_id,
        "page": page,
        "section": section,
        "element": element,
        "description": description,
    }


def validate_locator(value: Any, index: int) -> Dict[str, Any]:
    errors: List[str] = []
    _, locator = _validate_locator_collect(value, index, errors, strict=True)
    if errors or locator is None:
        raise PapersError(errors[0] if errors else "invalid evidence locator")
    return locator


def locator_refs(value: Any, field: str, known: set, *, required: bool = False) -> List[str]:
    refs = string_list(value, field)
    if required and not refs:
        raise PapersError("%s must contain at least one locator" % field)
    unknown = [ref for ref in refs if ref not in known]
    if unknown:
        raise PapersError("%s contains unknown locators: %s" % (field, ", ".join(unknown)))
    return refs


def _validate_complete_reading_collect(
    value: Any,
    errors: List[str],
    *,
    strict: bool = False,
) -> Optional[Dict[str, Any]]:
    if not isinstance(value, dict):
        errors.append("reading must be an object")
        return None
    required_top = READING_KEYS if strict else ("status", "understanding_summary", "credibility")
    missing_top = [key for key in required_top if key not in value]
    extra_top = [key for key in value if key not in READING_KEYS]
    if missing_top or extra_top:
        details = []
        if missing_top:
            details.append("missing: %s" % ", ".join(missing_top))
        if extra_top:
            details.append("extra: %s" % ", ".join(extra_top))
        errors.append("reading has invalid fields (%s)" % "; ".join(details))

    if "status" in value and value["status"] != "complete":
        errors.append("successful Reader patch requires reading.status=complete")

    understanding_summary = ""
    if "understanding_summary" in value:
        try:
            understanding_summary = nonempty_string(
                value["understanding_summary"], "reading.understanding_summary"
            )
        except PapersError as exc:
            errors.append(str(exc))

    methods = (
        _coerced_text_list_collect(value.get("methods"), "reading.methods", errors, allow_dict=not strict)
        if "methods" in value
        else []
    )
    notes = (
        _coerced_text_list_collect(value.get("notes"), "reading.notes", errors, allow_dict=not strict)
        if "notes" in value
        else []
    )

    locators: List[Dict[str, Any]] = []
    known: set = set()
    seen_locators: Dict[str, Dict[str, Any]] = {}
    if "evidence_locators" in value:
        raw_locators = value["evidence_locators"]
        if not isinstance(raw_locators, list):
            errors.append("reading.evidence_locators must be an array")
        else:
            for index, raw_locator in enumerate(raw_locators):
                before_count = len(errors)
                locator_id, normalized_locator = _validate_locator_collect(
                    raw_locator, index, errors, strict=strict
                )
                if locator_id is not None:
                    known.add(locator_id)
                if normalized_locator is None or len(errors) > before_count:
                    continue
                if locator_id in seen_locators:
                    if not strict and seen_locators[locator_id] == normalized_locator:
                        continue
                    errors.append(
                        "evidence_locators[%d]: duplicate locator id %s with conflicting content"
                        % (index, locator_id)
                        if seen_locators[locator_id] != normalized_locator
                        else "evidence_locators[%d]: evidence locator ids must be unique (%s)" % (index, locator_id)
                    )
                    continue
                seen_locators[locator_id] = normalized_locator
                locators.append(normalized_locator)

    experiment = empty_experimental_setup()
    if "experimental_setup" in value and not (not strict and value["experimental_setup"] is None):
        raw_experiment = value["experimental_setup"]
        if not isinstance(raw_experiment, dict):
            errors.append("experimental_setup must be an object")
        else:
            missing_exp = [key for key in EXPERIMENT_KEYS if strict and key not in raw_experiment]
            extra_exp = [key for key in raw_experiment if key not in EXPERIMENT_KEYS]
            if missing_exp or extra_exp:
                details = []
                if missing_exp:
                    details.append("missing: %s" % ", ".join(missing_exp))
                if extra_exp:
                    details.append("extra: %s" % ", ".join(extra_exp))
                errors.append("experimental_setup has invalid fields (%s)" % "; ".join(details))
            for key in EXPERIMENT_KEYS:
                if key in raw_experiment:
                    experiment[key] = _coerced_text_list_collect(
                        raw_experiment[key], "experimental_setup.%s" % key, errors, allow_dict=not strict
                    )

    claims: List[Dict[str, Any]] = []
    if "key_claims" in value:
        raw_claims = value["key_claims"]
        if not isinstance(raw_claims, list):
            errors.append("reading.key_claims must be an array")
        else:
            claim_keys = ("claim", "evidence_locators", "internal_support", "support_rationale")
            for index, raw_claim in enumerate(raw_claims):
                context = "key_claims[%d]" % index
                if not isinstance(raw_claim, dict):
                    errors.append("%s must be an object" % context)
                    continue
                missing_c = [key for key in claim_keys if key not in raw_claim]
                extra_c = [key for key in raw_claim if key not in claim_keys]
                if missing_c or extra_c:
                    details = []
                    if missing_c:
                        details.append("missing: %s" % ", ".join(missing_c))
                    if extra_c:
                        details.append("extra: %s" % ", ".join(extra_c))
                    errors.append("%s has invalid fields (%s)" % (context, "; ".join(details)))
                claim_text = ""
                if "claim" in raw_claim:
                    try:
                        claim_text = nonempty_string(raw_claim["claim"], "%s.claim" % context)
                    except PapersError as exc:
                        errors.append(str(exc))
                internal_support = raw_claim.get("internal_support")
                if "internal_support" in raw_claim and internal_support not in INTERNAL_SUPPORT:
                    errors.append("%s.internal_support is invalid" % context)
                rationale_text = ""
                if "support_rationale" in raw_claim:
                    try:
                        rationale_text = nonempty_string(
                            raw_claim["support_rationale"], "%s.support_rationale" % context
                        )
                    except PapersError as exc:
                        errors.append(str(exc))
                refs = (
                    _locator_refs_collect(
                        raw_claim["evidence_locators"], "%s.evidence_locators" % context, known, errors, required=True
                    )
                    if "evidence_locators" in raw_claim
                    else []
                )
                claims.append({
                    "claim": claim_text,
                    "evidence_locators": refs,
                    "internal_support": internal_support,
                    "support_rationale": rationale_text,
                })

    limitations: List[Dict[str, Any]] = []
    if "limitations" in value:
        raw_limitations = value["limitations"]
        if not isinstance(raw_limitations, list):
            errors.append("reading.limitations must be an array")
        else:
            lim_allowed = ("description", "source", "evidence_locators")
            lim_required = lim_allowed if strict else ("description", "source")
            for index, raw_lim in enumerate(raw_limitations):
                context = "reading.limitations[%d]" % index
                if not isinstance(raw_lim, dict):
                    errors.append("%s must be an object" % context)
                    continue
                missing_l = [key for key in lim_required if key not in raw_lim]
                extra_l = [key for key in raw_lim if key not in lim_allowed]
                if missing_l or extra_l:
                    details = []
                    if missing_l:
                        details.append("missing: %s" % ", ".join(missing_l))
                    if extra_l:
                        details.append("extra: %s" % ", ".join(extra_l))
                    errors.append("%s has invalid fields (%s)" % (context, "; ".join(details)))
                desc = ""
                if "description" in raw_lim:
                    try:
                        desc = nonempty_string(raw_lim["description"], "%s.description" % context)
                    except PapersError as exc:
                        errors.append(str(exc))
                source = raw_lim.get("source")
                if "source" in raw_lim and source not in ("authors", "reader"):
                    errors.append("%s.source must be authors or reader" % context)
                refs = (
                    _locator_refs_collect(
                        raw_lim["evidence_locators"], "%s.evidence_locators" % context, known, errors, required=False
                    )
                    if "evidence_locators" in raw_lim
                    else []
                )
                limitations.append({
                    "description": desc,
                    "source": source,
                    "evidence_locators": refs,
                })

    artifacts = empty_artifacts()
    if "artifacts" in value and not (not strict and value["artifacts"] is None):
        raw_artifacts = value["artifacts"]
        if not isinstance(raw_artifacts, dict):
            errors.append("artifacts must be an object")
        else:
            missing_art = [key for key in ARTIFACT_TYPES if strict and key not in raw_artifacts]
            extra_art = [key for key in raw_artifacts if key not in ARTIFACT_TYPES]
            if missing_art or extra_art:
                details = []
                if missing_art:
                    details.append("missing: %s" % ", ".join(missing_art))
                if extra_art:
                    details.append("extra: %s" % ", ".join(extra_art))
                errors.append("artifacts has invalid fields (%s)" % "; ".join(details))
            for category in ARTIFACT_TYPES:
                if category not in raw_artifacts or (not strict and raw_artifacts[category] is None):
                    continue
                group = raw_artifacts[category]
                group_ctx = "artifacts.%s" % category
                if not isinstance(group, dict):
                    errors.append("%s must be an object" % group_ctx)
                    continue
                grp_allowed = ("reported", "items")
                grp_required = grp_allowed if strict else ()
                missing_g = [key for key in grp_required if key not in group]
                extra_g = [key for key in group if key not in grp_allowed]
                if missing_g or extra_g:
                    details = []
                    if missing_g:
                        details.append("missing: %s" % ", ".join(missing_g))
                    if extra_g:
                        details.append("extra: %s" % ", ".join(extra_g))
                    errors.append("%s has invalid fields (%s)" % (group_ctx, "; ".join(details)))
                reported = group.get("reported")
                if not (reported is None or isinstance(reported, bool)):
                    errors.append("%s.reported must be true, false, or null" % group_ctx)
                raw_items = group.get("items") if "items" in group else ([] if not strict else None)
                if not isinstance(raw_items, list):
                    errors.append("%s.items must be an array" % group_ctx)
                    continue
                if reported is False and raw_items:
                    errors.append("an artifact reported=false group cannot contain items (%s)" % group_ctx)
                items: List[Dict[str, Any]] = []
                item_allowed = ("name", "url", "evidence_locators")
                item_required = item_allowed if strict else ()
                for index, raw_item in enumerate(raw_items):
                    item_ctx = "%s.items[%d]" % (group_ctx, index)
                    if not isinstance(raw_item, dict):
                        errors.append("%s must be an object" % item_ctx)
                        continue
                    missing_i = [key for key in item_required if key not in raw_item]
                    extra_i = [key for key in raw_item if key not in item_allowed]
                    if missing_i or extra_i:
                        details = []
                        if missing_i:
                            details.append("missing: %s" % ", ".join(missing_i))
                        if extra_i:
                            details.append("extra: %s" % ", ".join(extra_i))
                        errors.append("%s has invalid fields (%s)" % (item_ctx, "; ".join(details)))
                    name = None
                    try:
                        name = nullable_string(raw_item.get("name"), "%s.name" % item_ctx)
                    except PapersError as exc:
                        errors.append(str(exc))
                    url = None
                    try:
                        url = normalize_url(raw_item.get("url"), "%s.url" % item_ctx)
                    except PapersError as exc:
                        errors.append(str(exc))
                    if name is None and url is None:
                        errors.append("%s requires a name or URL" % item_ctx)
                    refs = (
                        _locator_refs_collect(
                            raw_item["evidence_locators"], "%s.evidence_locators" % item_ctx, known, errors, required=False
                        )
                        if "evidence_locators" in raw_item
                        else []
                    )
                    items.append({"name": name, "url": url, "evidence_locators": refs})
                if reported is True and not items:
                    errors.append("an artifact reported=true group requires at least one item (%s)" % group_ctx)
                artifacts[category] = {"reported": reported, "items": items}

    credibility = empty_credibility()
    if "credibility" in value:
        raw_cred = value["credibility"]
        if not isinstance(raw_cred, dict):
            errors.append("credibility must be an object")
        else:
            cred_required = CREDIBILITY_KEYS if strict else ("rationale",)
            missing_cred = [key for key in cred_required if key not in raw_cred]
            extra_cred = [key for key in raw_cred if key not in CREDIBILITY_KEYS]
            if missing_cred or extra_cred:
                details = []
                if missing_cred:
                    details.append("missing: %s" % ", ".join(missing_cred))
                if extra_cred:
                    details.append("extra: %s" % ", ".join(extra_cred))
                errors.append("credibility has invalid fields (%s)" % "; ".join(details))
            score = raw_cred.get("score")
            if score is not None and (isinstance(score, bool) or not isinstance(score, int) or not 1 <= score <= 5):
                errors.append("credibility.score must be null or an integer from 1 to 5")
            confidence = raw_cred.get("assessment_confidence")
            if confidence is not None and confidence not in ASSESSMENT_CONFIDENCE:
                errors.append("invalid credibility.assessment_confidence")
            if score is not None and confidence is None:
                errors.append("credibility.score requires credibility.assessment_confidence")
            rationale = ""
            if "rationale" in raw_cred:
                try:
                    rationale = nonempty_string(raw_cred["rationale"], "credibility.rationale")
                except PapersError as exc:
                    errors.append(str(exc))
            strengths = (
                _coerced_text_list_collect(
                    raw_cred["strengths"], "credibility.strengths", errors, allow_dict=not strict
                )
                if "strengths" in raw_cred
                else []
            )
            concerns = (
                _coerced_text_list_collect(
                    raw_cred["concerns"], "credibility.concerns", errors, allow_dict=not strict
                )
                if "concerns" in raw_cred
                else []
            )
            credibility = {
                "score": score,
                "assessment_confidence": confidence,
                "rationale": rationale,
                "strengths": strengths,
                "concerns": concerns,
            }

    if errors:
        return None
    return {
        "status": "complete",
        "understanding_summary": understanding_summary,
        "methods": methods,
        "experimental_setup": experiment,
        "key_claims": claims,
        "limitations": limitations,
        "artifacts": artifacts,
        "credibility": credibility,
        "evidence_locators": locators,
        "notes": notes,
    }


def validate_complete_reading(value: Any, *, strict: bool = False) -> Dict[str, Any]:
    errors: List[str] = []
    normalized = _validate_complete_reading_collect(value, errors, strict=strict)
    if errors or normalized is None:
        raise PapersError("reading validation failed:\n- " + "\n- ".join(errors or ["invalid reading"]))
    return normalized


def validate_failed_reading(value: Any) -> Dict[str, Any]:
    value = exact_object(value, READING_KEYS, "failed reading")
    notes = value["notes"]
    if not isinstance(notes, list) or len(notes) != 1 or not isinstance(notes[0], str):
        raise PapersError("failed reading requires exactly one concise note")
    if not re.fullmatch(r"(?:reader_failed|timeout|invalid_output|file_invalid|paper_mismatch): .+", notes[0], flags=re.S):
        raise PapersError("failed reading note must start with its error type")
    expected = empty_reading()
    expected["status"] = "failed"
    expected["notes"] = notes
    if value != expected:
        raise PapersError("failed reading must keep all non-note fields empty")
    return copy.deepcopy(value)


def validate_patch(value: Any) -> Dict[str, Any]:
    if not isinstance(value, dict):
        raise PapersError("Reader patch must be an object")
    errors: List[str] = []
    missing = [key for key in PATCH_KEYS if key not in value]
    extra = [key for key in value if key not in PATCH_KEYS]
    if missing or extra:
        details = []
        if missing:
            details.append("missing: %s" % ", ".join(missing))
        if extra:
            details.append("extra: %s" % ", ".join(extra))
        errors.append("Reader patch has invalid fields (%s)" % "; ".join(details))

    if "schema_version" in value and value["schema_version"] != READER_PATCH_SCHEMA:
        errors.append("Reader patch schema_version must be %s" % READER_PATCH_SCHEMA)

    assignment_id = ""
    if "assignment_id" in value:
        try:
            assignment_id = nonempty_string(value["assignment_id"], "assignment_id")
        except PapersError as exc:
            errors.append(str(exc))

    paper_id = ""
    if "paper_id" in value:
        try:
            paper_id = nonempty_string(value["paper_id"], "paper_id")
        except PapersError as exc:
            errors.append(str(exc))

    digest = ""
    if "expected_fulltext_sha256" in value:
        try:
            digest = nonempty_string(value["expected_fulltext_sha256"], "expected_fulltext_sha256")
        except PapersError as exc:
            errors.append(str(exc))
        else:
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                errors.append("expected_fulltext_sha256 must be a lowercase SHA-256")

    status = value.get("status")
    reading: Optional[Dict[str, Any]] = None
    error: Optional[Dict[str, Any]] = None
    if status == "success":
        if value.get("error") is not None:
            errors.append("successful Reader patch error must be null")
        if "reading" in value:
            reading = _validate_complete_reading_collect(value["reading"], errors, strict=False)
    elif status == "failure":
        if value.get("reading") is not None:
            errors.append("failed Reader patch reading must be null")
        if "error" in value:
            raw_error = value["error"]
            if not isinstance(raw_error, dict):
                errors.append("Reader error must be an object")
            else:
                missing_e = [key for key in ("type", "detail") if key not in raw_error]
                extra_e = [key for key in raw_error if key not in ("type", "detail")]
                if missing_e or extra_e:
                    details = []
                    if missing_e:
                        details.append("missing: %s" % ", ".join(missing_e))
                    if extra_e:
                        details.append("extra: %s" % ", ".join(extra_e))
                    errors.append("Reader error has invalid fields (%s)" % "; ".join(details))
                err_type = raw_error.get("type")
                if "type" in raw_error and err_type not in READER_ERRORS:
                    errors.append("invalid Reader error type")
                err_detail = ""
                if "detail" in raw_error:
                    try:
                        err_detail = credential_free_detail(raw_error["detail"])
                    except PapersError as exc:
                        errors.append(str(exc))
                if not missing_e and not extra_e and err_type in READER_ERRORS and err_detail:
                    error = {"type": err_type, "detail": err_detail}
    elif "status" in value:
        errors.append("Reader patch status must be success or failure")

    if errors:
        raise PapersError("Reader patch validation failed:\n- " + "\n- ".join(errors))
    return {
        "schema_version": READER_PATCH_SCHEMA,
        "assignment_id": assignment_id,
        "paper_id": paper_id,
        "expected_fulltext_sha256": digest,
        "status": status,
        "reading": reading,
        "error": error,
    }


def quarantine_fulltext(out_dir: Path, paper_id: str, path: Path, digest: str, fulltext_format: str) -> Path:
    rejected = out_dir / ".deepfetch" / "rejected-fulltext"
    rejected.mkdir(parents=True, exist_ok=True)
    destination = rejected / ("%s-%s.%s" % (safe_stem(paper_id), digest, fulltext_format))
    if destination.exists():
        if not destination.is_file() or sha256_file(destination) != digest:
            raise PapersError("rejected-fulltext destination has conflicting content")
        path.unlink()
    else:
        os.replace(path, destination)
    return destination


def command_apply_reader(args: argparse.Namespace) -> None:
    out_dir = resolve_out_dir(args.out_dir)
    patch = validate_patch(read_json(Path(args.result)))
    dry_run = bool(getattr(args, "dry_run", False))
    lock_ctx = validation_lock(out_dir) if dry_run else ledger_lock(out_dir)
    with lock_ctx:
        ledger = load_ledger(out_dir)
        state = load_state(out_dir, allow_missing=False)
        assignment = state["assignments"].get(patch["assignment_id"])
        if assignment is None:
            raise PapersError("unknown Reader assignment_id")
        if assignment["status"] != "pending":
            raise PapersError("Reader assignment was already consumed")
        if assignment["paper_id"] != patch["paper_id"]:
            raise PapersError("Reader patch paper_id does not match its assignment")
        if assignment["fulltext_sha256"] != patch["expected_fulltext_sha256"]:
            raise PapersError("Reader patch SHA-256 does not match its assignment")
        paper = ledger["papers"].get(patch["paper_id"])
        if paper is None:
            raise PapersError("assigned paper no longer exists")
        relative = paper["fulltext_path"]
        record = state["fulltexts"].get(patch["paper_id"])
        if relative != assignment["fulltext_path"] or record is None or record["sha256"] != patch["expected_fulltext_sha256"]:
            raise PapersError("Reader assignment is stale after fulltext replacement")
        path = safe_public_fulltext(out_dir, relative)
        if path is None or not path.is_file() or sha256_file(path) != patch["expected_fulltext_sha256"]:
            raise PapersError("registered full text is missing or has a mismatched hash")
        if dry_run:
            output({
                "valid": True,
                "dry_run": True,
                "paper_id": patch["paper_id"],
                "status": patch["status"],
                "assignment_id": patch["assignment_id"],
                "error": patch["error"],
            })
            return

        if patch["status"] == "success":
            paper["reading"] = patch["reading"]
        elif patch["error"]["type"] in ("file_invalid", "paper_mismatch"):
            quarantine_fulltext(
                out_dir, patch["paper_id"], path, record["sha256"], record["format"],
            )
            paper["fulltext_path"] = None
            paper["reading"] = empty_reading()
            state["fulltexts"].pop(patch["paper_id"], None)
            state["failures"].append({
                "paper_id": patch["paper_id"],
                "code": patch["error"]["type"],
                "detail": patch["error"]["detail"],
                "recorded_at": now_iso(),
            })
            refresh_missing(ledger)
        else:
            paper["reading"] = failed_reading(patch["error"]["type"], patch["error"]["detail"])

        assignment["status"] = "consumed"
        assignment["consumed_at"] = now_iso()
        assignment["outcome"] = patch["status"]
        assignment["error"] = patch["error"]
        atomic_write_json(out_dir / "papers.json", ledger)
        save_state(out_dir, state)
    output({
        "paper_id": patch["paper_id"], "status": patch["status"],
        "assignment_id": patch["assignment_id"], "error": patch["error"],
    })


def validate_public_ledger(out_dir: Path, ledger: Dict[str, Any], state: Dict[str, Any], *, final: bool, literature_access_mode: str = "oa_then_institution") -> List[str]:
    errors: List[str] = []

    def check(function, prefix: str) -> None:
        try:
            function()
        except (PapersError, KeyError, TypeError, ValueError, OSError) as exc:
            errors.append("%s: %s" % (prefix, exc))

    check(lambda: exact_object(ledger, TOP_KEYS, "papers.json"), "schema")
    if ledger.get("schema_version") != LEDGER_SCHEMA:
        errors.append("schema: schema_version must be %s" % LEDGER_SCHEMA)

    topic = ledger.get("topic")
    check(lambda: exact_object(topic, TOPIC_KEYS, "topic"), "topic")
    if isinstance(topic, dict) and all(key in topic for key in TOPIC_KEYS):
        check(lambda: nonempty_string(topic["input"], "topic.input"), "topic")
        if final:
            check(lambda: nonempty_string(topic["interpretation"], "topic.interpretation"), "topic")
        else:
            check(lambda: nullable_string(topic["interpretation"], "topic.interpretation"), "topic")
        check(lambda: string_list(topic["search_concepts"], "topic.search_concepts"), "topic")
        check(lambda: string_list(topic["scope_notes"], "topic.scope_notes"), "topic")
        if final and literature_access_mode != "provided_only" and not topic["search_concepts"]:
            errors.append("topic: final output requires at least one search concept")

    run = ledger.get("run")
    check(lambda: exact_object(run, RUN_KEYS, "run"), "run")
    if isinstance(run, dict) and all(key in run for key in RUN_KEYS):
        intensity = run["intensity"]
        if intensity not in INTENSITY_BUDGETS:
            errors.append("run: invalid intensity")
        elif run["active_search_budget_minutes"] != INTENSITY_BUDGETS[intensity]:
            errors.append("run: budget does not match intensity")
        elapsed = run["active_search_elapsed_seconds"]
        check(lambda: nonnegative_integer(elapsed, "run.active_search_elapsed_seconds"), "run")
        dimensions = run["dimensions_used"]
        check(lambda: string_list(dimensions, "run.dimensions_used"), "run")
        if isinstance(dimensions, list):
            unknown = [value for value in dimensions if value not in SEARCH_DIMENSIONS]
            if unknown:
                errors.append("run: unknown search dimensions: %s" % ", ".join(unknown))
            if len(dimensions) != len(set(dimensions)):
                errors.append("run: duplicate search dimensions")
            if literature_access_mode == "provided_only" and (dimensions or elapsed != 0):
                errors.append("run: provided_only must not claim external discovery or active search time")
            if (
                final
                and literature_access_mode != "provided_only"
                and isinstance(ledger.get("paper_order"), list)
                and ledger["paper_order"]
                and not dimensions
            ):
                errors.append("run: final non-empty output must record at least one search dimension")
        if final:
            check(lambda: nonempty_string(run["stopping_reason"], "run.stopping_reason"), "run")
        else:
            check(lambda: nullable_string(run["stopping_reason"], "run.stopping_reason"), "run")

    order = ledger.get("paper_order")
    papers = ledger.get("papers")
    if not isinstance(order, list) or not isinstance(papers, dict):
        errors.append("schema: paper_order must be an array and papers must be an object")
        return errors
    if not all(isinstance(item, str) and item for item in order):
        errors.append("schema: paper_order entries must be non-empty strings")
    elif len(order) != len(set(order)) or set(order) != set(papers):
        errors.append("schema: paper_order and papers keys disagree or contain duplicates")
    check(lambda: string_list(ledger.get("limitations"), "limitations"), "limitations")
    try:
        fulltext_count = len(registered_fulltext_ids(ledger))
        if fulltext_count > MAX_FULLTEXT_PAPERS:
            errors.append(
                "fulltext limit: %d registered papers exceeds the maximum of %d"
                % (fulltext_count, MAX_FULLTEXT_PAPERS)
            )
    except PapersError as exc:
        errors.append("fulltext limit: %s" % exc)
    admitted_count = len(reader_admitted_ids(state))
    if admitted_count > MAX_FULLTEXT_PAPERS:
        errors.append(
            "Reader limit: %d distinct admitted papers exceeds the maximum of %d"
            % (admitted_count, MAX_FULLTEXT_PAPERS)
        )
    complete_count = sum(
        isinstance(paper, dict)
        and isinstance(paper.get("reading"), dict)
        and paper["reading"].get("status") == "complete"
        for paper in papers.values()
    )
    if complete_count > MAX_FULLTEXT_PAPERS:
        errors.append(
            "Reader limit: %d completed papers exceeds the maximum of %d"
            % (complete_count, MAX_FULLTEXT_PAPERS)
        )
    try:
        if ledger.get("missing_fulltexts") != derive_missing(ledger):
            errors.append("missing_fulltexts: must equal the exact derived ordered list")
    except PapersError as exc:
        errors.append("missing_fulltexts: %s" % exc)

    for paper_id, paper in papers.items():
        prefix = "paper %s" % paper_id
        paper_keys = (*PAPER_KEYS, "paper_version", "discovery_origins")
        check(lambda paper=paper: exact_object(paper, paper_keys, "paper"), prefix)
        if not isinstance(paper, dict) or any(key not in paper for key in PAPER_KEYS):
            continue
        identity = paper["identity"]
        metadata = paper["metadata"]
        pre = paper["pre_understanding"]
        reading = paper["reading"]
        check(lambda: exact_object(identity, IDENTITY_KEYS, "identity"), prefix)
        if isinstance(identity, dict) and all(key in identity for key in IDENTITY_KEYS):
            if identity["paper_id"] != paper_id:
                errors.append("%s: identity.paper_id disagrees with its map key" % prefix)
            check(lambda: normalize_title(identity["title"]), prefix)
            check(lambda: normalize_doi(identity["doi"]), prefix)
            check(lambda: normalize_arxiv(identity["arxiv_id"]), prefix)
            check(lambda: normalize_openalex(identity["openalex_id"]), prefix)
            try:
                canonical_doi = normalize_doi(identity["doi"])
                canonical_arxiv = normalize_arxiv(identity["arxiv_id"])
                canonical_openalex = normalize_openalex(identity["openalex_id"])
                for field, canonical in (
                    ("doi", canonical_doi), ("arxiv_id", canonical_arxiv),
                    ("openalex_id", canonical_openalex),
                ):
                    if identity[field] != canonical:
                        errors.append("%s: identity.%s is not canonical" % (prefix, field))
                item = normalized_intake(
                    {"identity": identity, "paper_version": paper.get("paper_version"), "discovery_origins": paper.get("discovery_origins")},
                    enforce_discovery_origins_env=False,
                )
                if literature_access_mode == "provided_only" and item["discovery_origins"]:
                    errors.append("%s: provided_only requires discovery_origins=[]; "
                                  "retain material receipts in the accepted input binding" % prefix)
                elif item["discovery_origins"] and discovery_origins_disallowed():
                    errors.append("%s: discovery_origins must be [] when no supplemental search sources "
                                  "(deepfetch_source_action) are enabled; do not put openalex/arxiv/web "
                                  "search strings in discovery_origins" % prefix)
                identity_prefix = paper_id.partition(":")[0]
                identity_field = {"doi": "doi", "arxiv": "arxiv_id", "openalex": "openalex_id"}.get(identity_prefix)
                if identity_field is None or not item[identity_field]:
                    errors.append("%s: paper_id disagrees with identity" % prefix)
                else:
                    clean_base = "%s:%s" % (identity_prefix, item[identity_field])
                    if paper_id != clean_base:
                        suffix_match = re.fullmatch(r"@v([2-9]|[1-9][0-9]+)", paper_id[len(clean_base):])
                        if not paper_id.startswith(clean_base) or suffix_match is None:
                            errors.append("%s: paper_id must be clean %s or %s@vN (N>=2)" % (prefix, clean_base, clean_base))
            except (PapersError, KeyError, TypeError) as exc:
                errors.append("%s: %s" % (prefix, exc))

        check(lambda: exact_object(metadata, METADATA_KEYS, "metadata"), prefix)
        if isinstance(metadata, dict) and all(key in metadata for key in METADATA_KEYS):
            check(lambda: string_list(metadata["authors"], "metadata.authors"), prefix)
            check(lambda: string_list(metadata["institutions"], "metadata.institutions"), prefix)
            check(lambda: normalize_year(metadata["year"]), prefix)
            for field in ("venue", "publisher", "abstract"):
                check(lambda field=field: nullable_string(metadata[field], "metadata.%s" % field), prefix)
            check(
                lambda: rfc3339_string(
                    metadata["citation_count_observed_at"],
                    "metadata.citation_count_observed_at",
                ),
                prefix,
            )
            check(lambda: nonnegative_integer(metadata["cited_by_count"], "metadata.cited_by_count"), prefix)
            if metadata["cited_by_count"] is None and metadata["citation_count_observed_at"] is not None:
                errors.append("%s: citation_count_observed_at must be null when cited_by_count is null" % prefix)
            if metadata["cited_by_count"] is not None and metadata["citation_count_observed_at"] is None:
                errors.append("%s: cited_by_count requires citation_count_observed_at" % prefix)
            try:
                urls = string_list(metadata["source_urls"], "metadata.source_urls")
                for url in urls:
                    normalize_url(url, "metadata.source_urls item")
            except PapersError as exc:
                errors.append("%s: %s" % (prefix, exc))

        check(lambda: exact_object(pre, PRE_KEYS, "pre_understanding"), prefix)
        if isinstance(pre, dict) and all(key in pre for key in PRE_KEYS):
            check(
                (lambda: nonempty_string(pre["summary"], "pre_understanding.summary"))
                if final else (lambda: nullable_string(pre["summary"], "pre_understanding.summary")),
                prefix,
            )
            if pre["evidence_level"] not in PRE_EVIDENCE_LEVELS:
                errors.append("%s: invalid pre-understanding evidence_level" % prefix)
            if not isinstance(pre["basis"], list):
                errors.append("%s: pre_understanding.basis must be an array" % prefix)
            else:
                if final and not pre["basis"]:
                    errors.append("%s: final pre-understanding requires a basis" % prefix)
                for basis in pre["basis"]:
                    check(lambda basis=basis: normalize_basis(basis), prefix)
                if final:
                    types = {item.get("type") for item in pre["basis"] if isinstance(item, dict)}
                    required = {"title_only": "title", "citation_context": "citation_context", "abstract_supported": "abstract"}.get(pre["evidence_level"])
                    if required and required not in types:
                        errors.append("%s: evidence_level requires a %s basis" % (prefix, required))
            if final:
                check(lambda: nonempty_string(pre["why_included"], "pre_understanding.why_included"), prefix)
            else:
                check(lambda: nullable_string(pre["why_included"], "pre_understanding.why_included"), prefix)
            check(lambda: nullable_string(pre["uncertainty"], "pre_understanding.uncertainty"), prefix)
            if final and pre["evidence_level"] == "abstract_supported" and not (isinstance(metadata, dict) and isinstance(metadata.get("abstract"), str) and metadata["abstract"].strip()):
                errors.append("%s: abstract_supported requires metadata.abstract" % prefix)

        relative = paper["fulltext_path"]
        if relative is not None and not isinstance(relative, str):
            errors.append("%s: fulltext_path must be a relative string or null" % prefix)
        path = safe_public_fulltext(out_dir, relative) if relative is not None else None
        if relative is not None:
            if path is None or not path.is_file():
                errors.append("%s: fulltext_path is unsafe or missing" % prefix)
            else:
                try:
                    fulltext_format = inspect_fulltext(path)
                    digest = sha256_file(path)
                    if digest_from_public_filename(path) != digest:
                        errors.append("%s: fulltext filename/hash mismatch" % prefix)
                    record = state["fulltexts"].get(paper_id)
                    if record is not None and record != {"path": relative, "sha256": digest, "format": fulltext_format}:
                        errors.append("%s: private fulltext state mismatch" % prefix)
                except (PapersError, OSError) as exc:
                    errors.append("%s: invalid fulltext: %s" % (prefix, exc))

        if reading == empty_reading():
            pass
        elif isinstance(reading, dict) and reading.get("status") == "pending" and relative is not None:
            pending_shape = empty_reading()
            pending_shape["status"] = "pending"
            if reading != pending_shape:
                errors.append("%s: pending reading must match empty reading shape with status=pending" % prefix)
        elif isinstance(reading, dict) and reading.get("status") == "complete":
            check(lambda reading=reading: validate_complete_reading(reading, strict=True), prefix)
            if relative is None:
                errors.append("%s: complete reading requires fulltext_path" % prefix)
        elif isinstance(reading, dict) and reading.get("status") == "failed":
            check(lambda reading=reading: validate_failed_reading(reading), prefix)
            if relative is None:
                errors.append("%s: failed reading requires fulltext_path" % prefix)
        else:
            errors.append("%s: reading must be exact not_read, pending, complete, or failed shape" % prefix)
        if relative is None and isinstance(reading, dict) and reading.get("status") != "not_read":
            errors.append("%s: a missing fulltext requires reading.status=not_read" % prefix)
    return errors


def final_artifact_errors(out_dir: Path, ledger: Dict[str, Any], state: Dict[str, Any]) -> List[str]:
    errors = []
    allowed_root_entries = {"papers.json", "summary.md", "fulltext", ".deepfetch"}
    try:
        unexpected = sorted(path.name for path in out_dir.iterdir() if path.name not in allowed_root_entries)
    except OSError as exc:
        errors.append("output root cannot be inspected (%s)" % exc)
    else:
        if unexpected:
            errors.append("unexpected output-root entries: %s" % ", ".join(unexpected))
    summary_path = out_dir / "summary.md"
    try:
        summary = summary_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        errors.append("summary.md is missing or invalid UTF-8 (%s)" % exc)
    else:
        if not summary.strip():
            errors.append("summary.md must be non-empty")
        citations = [match.group(1) for match in SUMMARY_CITATION_RE.finditer(summary)]
        unknown = sorted(set(citations) - set(ledger["papers"]))
        if unknown:
            errors.append("summary.md cites unknown paper IDs: %s" % ", ".join(unknown))
        if ledger["papers"] and not citations:
            errors.append("summary.md must cite at least one paper_id as [paper_id] or `paper_id`")

    fulltext_dir = out_dir / "fulltext"
    if not fulltext_dir.is_dir():
        errors.append("fulltext/ directory is missing")
    else:
        referenced = {
            paper["fulltext_path"] for paper in ledger["papers"].values()
            if paper["fulltext_path"] is not None
        }
        orphans = sorted(
            path.relative_to(out_dir).as_posix() for path in fulltext_dir.rglob("*")
            if path.is_file() and path.relative_to(out_dir).as_posix() not in referenced
        )
        if orphans:
            errors.append("unreferenced public fulltext files: %s" % ", ".join(orphans))
    return errors


def collect_validation_errors(out_dir: Path, *, final: bool, literature_access_mode: str = "oa_then_institution") -> Tuple[Dict[str, Any], Dict[str, Any], List[str]]:
    ledger = load_ledger(out_dir)
    state = load_state(out_dir)
    errors = validate_public_ledger(out_dir, ledger, state, final=final, literature_access_mode=literature_access_mode)
    if final:
        errors.extend(final_artifact_errors(out_dir, ledger, state))
    return ledger, state, errors


def command_validate(args: argparse.Namespace) -> None:
    out_dir = resolve_out_dir(args.out_dir)
    with validation_lock(out_dir):
        ledger, _, errors = collect_validation_errors(out_dir, final=args.final, literature_access_mode=args.literature_access_mode)
    if errors:
        raise PapersError("validation failed:\n- " + "\n- ".join(errors))
    output({"valid": True, "final": bool(args.final), "paper_count": len(ledger["paper_order"])})


def command_finalize(args: argparse.Namespace) -> None:
    out_dir = resolve_out_dir(args.out_dir)
    with ledger_lock(out_dir):
        ledger = load_ledger(out_dir)
        state = load_state(out_dir)
        pending_paper_ids = {
            item.get("paper_id")
            for item in (state.get("assignments") or {}).values()
            if isinstance(item, dict) and item.get("status") == "pending"
        }
        updated = False
        for paper_id, paper in ledger.get("papers", {}).items():
            if (
                paper_id in pending_paper_ids
                and isinstance(paper, dict)
                and paper.get("fulltext_path") is not None
                and isinstance(paper.get("reading"), dict)
                and paper["reading"].get("status") == "not_read"
            ):
                paper["reading"]["status"] = "pending"
                updated = True
        if updated:
            atomic_write_json(out_dir / "papers.json", ledger)
        ledger, _, errors = collect_validation_errors(out_dir, final=True, literature_access_mode=args.literature_access_mode)
        if errors:
            raise PapersError("validation failed:\n- " + "\n- ".join(errors))
    if not args.keep_debug_state:
        private_dir = out_dir / ".deepfetch"
        if private_dir.exists():
            shutil.rmtree(private_dir)
    output({
        "finalized": True,
        "paper_count": len(ledger["paper_order"]),
        "debug_state_kept": bool(args.keep_debug_state),
    })


def add_selector(parser: argparse.ArgumentParser) -> None:
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--paper-id")
    selector.add_argument("--title")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage DeepFetch v4 papers.json and Reader patches")
    commands = parser.add_subparsers(dest="command", required=True)
    out_dir_required = not bool((os.environ.get(PUBLIC_OUTPUT_ROOT_ENV) or "").strip())

    init = commands.add_parser("init")
    init.add_argument("--out-dir", required=out_dir_required)
    topic = init.add_mutually_exclusive_group(required=True)
    topic.add_argument("--topic")
    topic.add_argument("--topic-file")
    init.add_argument("--interpretation")
    init.add_argument("--concept", action="append", dest="concepts", default=[])
    init.add_argument("--scope-note", action="append", dest="scope_notes", default=[])
    init.add_argument("--intensity", choices=tuple(INTENSITY_BUDGETS), default="medium")
    init.set_defaults(function=command_init)

    update = commands.add_parser("update-run")
    update.add_argument("--out-dir", required=out_dir_required)
    update.add_argument("--elapsed", type=int)
    update.add_argument("--dimension", action="append", dest="dimensions", choices=SEARCH_DIMENSIONS, default=[])
    update.add_argument("--stopping-reason")
    update.add_argument("--freeze-paper-id", action="append", dest="freeze_paper_ids", default=[])
    update.set_defaults(function=command_update_run)

    upsert = commands.add_parser("upsert")
    upsert.add_argument("--out-dir", required=out_dir_required)
    upsert.add_argument("--input", required=True, help="JSON file or - for stdin")
    upsert.set_defaults(function=command_upsert)

    register = commands.add_parser("register-fulltext")
    register.add_argument("--out-dir", required=out_dir_required)
    add_selector(register)
    register.add_argument("--file", required=True)
    register.set_defaults(function=command_register_fulltext)

    failure = commands.add_parser("record-failure")
    failure.add_argument("--out-dir", required=out_dir_required)
    add_selector(failure)
    failure.add_argument("--code", default="download_failed")
    failure.add_argument("--detail", required=True)
    failure.add_argument("--material-limitation")
    failure.set_defaults(function=command_record_failure)

    prepare = commands.add_parser("prepare-readers")
    prepare.add_argument("--out-dir", required=out_dir_required)
    prepare.add_argument("--task", required=True)
    prepare.add_argument("--jobs-dir")
    prepare.set_defaults(function=command_prepare_readers)

    apply_reader = commands.add_parser("apply-reader")
    apply_reader.add_argument("--out-dir", required=out_dir_required)
    apply_reader.add_argument("--result", required=True)
    apply_reader.add_argument("--dry-run", action="store_true")
    apply_reader.set_defaults(function=command_apply_reader)

    validate = commands.add_parser("validate")
    validate.add_argument("--out-dir", required=out_dir_required)
    validate.add_argument("--final", action="store_true")
    validate.add_argument("--literature-access-mode", choices=("oa_only", "oa_then_institution", "provided_only"), default="oa_then_institution")
    validate.set_defaults(function=command_validate)

    finalize = commands.add_parser("finalize")
    finalize.add_argument("--out-dir", required=out_dir_required)
    finalize.add_argument("--keep-debug-state", action="store_true")
    finalize.add_argument("--literature-access-mode", choices=("oa_only", "oa_then_institution", "provided_only"), default="oa_then_institution")
    finalize.set_defaults(function=command_finalize)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        args.function(args)
        return 0
    except PapersError as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 2
    except (OSError, UnicodeError) as exc:
        print("ERROR: filesystem operation failed: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
