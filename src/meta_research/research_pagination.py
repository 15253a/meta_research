"""Shared pagination, ReaderRef, and BytePage primitives across Meta Research.

No stored cursor or historical cache: callers read revision identities and the
page in one Owner snapshot. Unrelated scopes do not invalidate continuation.
"""
from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping
import json
from pathlib import PurePosixPath
import re

from meta_research.errors import DomainRejected
from meta_research.owners.common import (
    OwnerConflict,
    canonical_json,
    deterministic_short_ref,
)

DEFAULT_LIST_PAGE_LIMIT = 20
MAX_LIST_PAGE_LIMIT = 25
DEFAULT_BYTE_PAGE_LIMIT = 16384
MAX_BYTE_PAGE_LIMIT = 65536
QUERY_REVISION_PATTERN = r"^qrev_[0-9a-z]{12}$"
VERSION_STALE_RETRY_MESSAGE = "数据已更新，请省略 query_revision 从 offset=0 重查"
BINARY_READ_HINT = (
    "Read-only path. Read directly in place (do not copy large files); "
    "write derived outputs to your workspace."
)

_BINARY_MEDIA_PREFIXES = ("image/", "audio/", "video/")
_BINARY_MEDIA_TYPES = frozenset({
    "application/pdf",
    "application/zip",
    "application/x-zip-compressed",
    "application/gzip",
    "application/x-gzip",
    "application/x-tar",
    "application/x-7z-compressed",
    "application/x-rar-compressed",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/msword",
    "application/vnd.ms-excel",
    "application/x-hdf5",
    "application/x-parquet",
    "application/wasm",
})
_BINARY_EXTENSIONS = frozenset({
    ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".tiff",
    ".mp3", ".wav", ".ogg", ".flac", ".mp4", ".mov", ".avi", ".mkv", ".webm",
    ".zip", ".gz", ".tar", ".tgz", ".bz2", ".xz", ".7z", ".rar",
    ".bin", ".exe", ".dll", ".so", ".dylib", ".wasm",
    ".pt", ".pth", ".ckpt", ".safetensors", ".onnx", ".npy", ".npz",
    ".h5", ".hdf5", ".parquet", ".feather", ".arrow", ".edf", ".bdf",
    ".docx", ".xlsx", ".pptx", ".doc", ".xls", ".ppt", ".sqlite", ".db",
})

_CURSOR_PREFIX = "cur1_"
_CURSOR_MAX_LENGTH = 2048
_CURSOR_MAX_OFFSET = 2**63 - 1
_CURSOR_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def encode_page_cursor(
    *,
    offset: int,
    query_revision: str | None = None,
    extra: dict[str, object] | None = None,
) -> str:
    """Encode an opaque stateless continuation cursor carrying offset and query_revision."""
    if type(offset) is not int or not (0 <= offset <= _CURSOR_MAX_OFFSET):
        raise OwnerConflict(
            "research_cursor_invalid",
            {
                "recovery_owner": "agent",
                "path": ["offset"],
                "message": "Pagination cursor offset must be a nonnegative 64-bit integer.",
            },
        )
    payload: dict[str, object] = {"v": 1, "offset": offset}
    if query_revision is not None:
        if not isinstance(query_revision, str) or not query_revision:
            raise OwnerConflict("research_cursor_invalid")
        payload["query_revision"] = query_revision
    if extra:
        for key, value in extra.items():
            if key in {"v", "offset", "query_revision"}:
                raise OwnerConflict("research_cursor_invalid")
            payload[key] = value
    encoded = (
        base64.urlsafe_b64encode(canonical_json(payload).encode("utf-8"))
        .decode("ascii")
        .rstrip("=")
    )
    return _CURSOR_PREFIX + encoded


def decode_page_cursor(cursor: object) -> dict[str, object]:
    """Decode and validate an opaque stateless continuation cursor."""
    if (
        not isinstance(cursor, str)
        or not cursor.startswith(_CURSOR_PREFIX)
        or len(cursor) > _CURSOR_MAX_LENGTH
    ):
        raise OwnerConflict(
            "research_cursor_invalid",
            {
                "recovery_owner": "agent",
                "path": ["cursor"],
                "message": "Pagination cursor is malformed or unsupported.",
            },
        )
    raw_token = cursor[len(_CURSOR_PREFIX):]
    if not raw_token or _CURSOR_TOKEN_RE.fullmatch(raw_token) is None:
        raise OwnerConflict(
            "research_cursor_invalid",
            {
                "recovery_owner": "agent",
                "path": ["cursor"],
                "message": "Pagination cursor contains invalid characters.",
            },
        )
    padded = raw_token + "=" * (-len(raw_token) % 4)
    try:
        decoded = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, binascii.Error) as error:
        raise OwnerConflict(
            "research_cursor_invalid",
            {
                "recovery_owner": "agent",
                "path": ["cursor"],
                "message": "Pagination cursor could not be decoded.",
            },
        ) from error
    if (
        not isinstance(decoded, dict)
        or type(decoded.get("v")) is not int
        or decoded["v"] != 1
        or type(decoded.get("offset")) is not int
        or not (0 <= decoded["offset"] <= _CURSOR_MAX_OFFSET)
        or (
            "query_revision" in decoded
            and (not isinstance(decoded["query_revision"], str) or not decoded["query_revision"])
        )
    ):
        raise OwnerConflict(
            "research_cursor_invalid",
            {
                "recovery_owner": "agent",
                "path": ["cursor"],
                "message": "Pagination cursor fields are invalid.",
            },
        )
    return decoded


def bind_page(
    scope,
    revision,
    *,
    offset=0,
    query_revision=None,
    cursor=None,
    require_revision=False,
):
    """Bind optional qrev_<12 base36> token without binding offset or limit."""
    normalized_scope = (
        {k: v for k, v in scope.items() if k not in {"limit", "offset"}}
        if isinstance(scope, Mapping)
        else scope
    )
    current = deterministic_short_ref(
        "qrev", {"scope": normalized_scope, "owner_revision": revision}
    )
    effective_revision = query_revision
    if cursor is not None:
        decoded = decode_page_cursor(cursor)
        cursor_revision = decoded.get("query_revision")
        if cursor_revision is not None:
            if effective_revision is not None and effective_revision != cursor_revision:
                raise DomainRejected(
                    "precondition.failed",
                    detail_kind="version_stale",
                    path="cursor",
                    message=VERSION_STALE_RETRY_MESSAGE,
                    legacy_code="research_query_changed",
                )
            effective_revision = cursor_revision
    if require_revision and offset and effective_revision is None:
        raise OwnerConflict(
            "research_query_revision_required",
            {
                "recovery_owner": "agent",
                "path": ["query_revision"],
                "message": "A continuation needs the first page query_revision.",
            },
        )
    if effective_revision is not None and effective_revision != current:
        raise DomainRejected(
            "precondition.failed",
            detail_kind="version_stale",
            path="query_revision",
            message=VERSION_STALE_RETRY_MESSAGE,
            legacy_code="research_query_changed",
        )
    return current


def carry_source_quest_ref(value: object, source_quest_ref: str | None):
    """Recursively inject source_quest_ref into every canonical ReaderRef inside value."""
    if not source_quest_ref:
        return value
    if isinstance(value, Mapping):
        if isinstance(value.get("operation_id"), str) and isinstance(value.get("arguments"), Mapping):
            rebuilt = canonical_reader(
                str(value["operation_id"]),
                {k: carry_source_quest_ref(v, source_quest_ref) for k, v in value["arguments"].items()},
                source_quest_ref=source_quest_ref,
            )
            for k, v in value.items():
                if k not in {"operation_id", "arguments"}:
                    rebuilt[k] = carry_source_quest_ref(v, source_quest_ref)
            return rebuilt
        return {k: carry_source_quest_ref(v, source_quest_ref) for k, v in value.items()}
    if isinstance(value, list):
        return [carry_source_quest_ref(item, source_quest_ref) for item in value]
    if isinstance(value, tuple):
        return tuple(carry_source_quest_ref(item, source_quest_ref) for item in value)
    return value


def canonical_reader(
    operation_id: str,
    arguments: Mapping[str, object],
    *,
    source_quest_ref: str | None = None,
) -> dict[str, object]:
    """Build canonical {"operation_id", "arguments"} ReaderRef."""
    args = dict(arguments)
    if source_quest_ref is not None:
        args["source_quest_ref"] = source_quest_ref
    return {"operation_id": operation_id, "arguments": args}


def with_reader_quest(
    reader: Mapping[str, object],
    source_quest_ref: str | None = None,
) -> dict[str, object]:
    """Normalize any reader shape to canonical ReaderRef and place source_quest_ref in arguments."""
    if isinstance(reader.get("operation_id"), str):
        op_id = str(reader["operation_id"])
        raw_args = reader.get("arguments")
        if isinstance(raw_args, Mapping):
            args = dict(raw_args)
        elif isinstance(reader.get("args"), Mapping):
            args = dict(reader["args"])  # type: ignore[arg-type]
        else:
            args = {k: v for k, v in reader.items() if k != "operation_id"}
    elif isinstance(reader.get("operation"), str):
        op_id = str(reader["operation"])
        raw_args = reader.get("arguments")
        if isinstance(raw_args, Mapping):
            args = dict(raw_args)
        elif isinstance(reader.get("args"), Mapping):
            args = dict(reader["args"])  # type: ignore[arg-type]
        else:
            args = {k: v for k, v in reader.items() if k != "operation"}
    else:
        op_id = "research_memory.content.read"
        args = dict(reader)
    return canonical_reader(op_id, args, source_quest_ref=source_quest_ref)


def compact_summary(value: object, *, max_chars: int = 200) -> str:
    """Normalize whitespace and bound a summary string to <= max_chars."""
    if not isinstance(value, str):
        return ""
    cleaned = " ".join(value.split())
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max(0, max_chars - 1)].rstrip() + "…"


def summary_head(
    *,
    ref: str,
    label: str,
    kind: str,
    summary: object,
    reader: Mapping[str, object],
) -> dict[str, object]:
    """Return the canonical 5-key PageEnvelope card header."""
    return {
        "ref": ref,
        "label": str(label or ref),
        "kind": str(kind),
        "summary": compact_summary(summary, max_chars=200),
        "reader": dict(reader),
    }


def page_envelope(
    *,
    items: list[dict[str, object]],
    total: int,
    offset: int,
    limit: int,
    next_offset: int | None,
    query_revision: str | None = None,
    **extra: object,
) -> dict[str, object]:
    """Build the unified PageEnvelope without result_state, scan_complete, or has_more."""
    payload: dict[str, object] = {
        "items": items,
        "total": total,
        "offset": offset,
        "limit": limit,
        "next_offset": next_offset,
    }
    if query_revision is not None:
        payload["query_revision"] = query_revision
    payload.update(extra)
    return payload


def text_byte_page(
    *,
    source_ref: str,
    entry_path: str | None,
    text: str,
    offset: int,
    next_offset: int | None,
    total_bytes: int,
    complete: bool,
    access_path: str | None,
    **extra: object,
) -> dict[str, object]:
    """Build the canonical 8-key text/JSON BytePageEnvelope."""
    is_complete = bool(complete)
    payload: dict[str, object] = {
        "source_ref": source_ref,
        "entry_path": entry_path,
        "text": text,
        "offset": offset,
        "next_offset": None if is_complete else next_offset,
        "total_bytes": total_bytes,
        "complete": is_complete,
        "access_path": access_path,
    }
    for key, value in extra.items():
        if key not in {"returned_bytes", "encoding"}:
            payload[key] = value
    return payload


def binary_byte_page(
    *,
    source_ref: str,
    entry_path: str | None,
    media_type: str,
    total_bytes: int,
    access_path: str | None,
    **extra: object,
) -> dict[str, object]:
    """Build the canonical binary BytePageEnvelope (text=None, exact hint, no base64)."""
    payload: dict[str, object] = {
        "source_ref": source_ref,
        "entry_path": entry_path,
        "text": None,
        "next_offset": None,
        "complete": True,
        "media_type": media_type or "application/octet-stream",
        "total_bytes": total_bytes,
        "access_path": access_path,
        "hint": BINARY_READ_HINT,
    }
    for key, value in extra.items():
        if key not in {"returned_bytes", "encoding", "base64", "content_base64"}:
            payload[key] = value
    return payload


def is_explicit_binary_media_type(
    media_type: str | None, entry_path: str | None = None
) -> bool:
    """Return True when media_type or filename extension denotes a binary artifact."""
    if isinstance(media_type, str) and media_type.strip():
        normalized = media_type.split(";", 1)[0].strip().lower()
        if normalized.startswith(_BINARY_MEDIA_PREFIXES) or normalized in _BINARY_MEDIA_TYPES:
            return True
    if isinstance(entry_path, str) and entry_path:
        suffix = PurePosixPath(entry_path).suffix.lower()
        if suffix in _BINARY_EXTENSIONS:
            return True
    return False


def _starts_valid_multibyte_utf8(sample: bytes) -> bool:
    """Return True if sample starts with a valid 2-4 byte UTF-8 character."""
    if not sample:
        return False
    first = sample[0]
    if 0xC2 <= first <= 0xDF:
        needed = 2
    elif 0xE0 <= first <= 0xEF:
        needed = 3
    elif 0xF0 <= first <= 0xF4:
        needed = 4
    else:
        return False
    if len(sample) < needed:
        return False
    try:
        sample[:needed].decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def decode_utf8_window(
    data: bytes,
    *,
    offset: int,
    limit: int,
    total_bytes: int,
    peek: bytes | None = None,
    media_type: str | None = None,
    entry_path: str | None = None,
    offset_error_code: str = "content_offset_invalid",
    limit_error_code: str = "content_page_invalid",
) -> tuple[str | None, int, bool]:
    """Decode a UTF-8 window safely on character boundaries or classify as binary.

    Returns ``(text_or_none, consumed_bytes, is_binary)``.
    Raises ``OwnerConflict`` if ``offset`` lands inside a UTF-8 character or
    ``limit`` is too small to fit the next complete UTF-8 character.
    """
    if is_explicit_binary_media_type(media_type, entry_path):
        return None, 0, True
    if b"\x00" in data or (peek is not None and b"\x00" in peek):
        return None, 0, True
    if total_bytes == 0 and offset == 0:
        return "", 0, False
    if not data:
        return "", 0, False
    try:
        return data.decode("utf-8"), len(data), False
    except UnicodeDecodeError as error:
        if error.reason == "unexpected end of data":
            if error.start > 0:
                trimmed = data[: error.start]
                return trimmed.decode("utf-8"), len(trimmed), False
            probe = peek if peek is not None else data
            if offset + len(data) < total_bytes and _starts_valid_multibyte_utf8(probe):
                raise OwnerConflict(
                    limit_error_code,
                    {
                        "recovery_owner": "agent",
                        "path": ["limit"],
                        "message": "limit is too small to fit the next UTF-8 character.",
                    },
                ) from error
            return None, 0, True
        if offset > 0 and error.start == 0 and (data[0] & 0xC0) == 0x80:
            raise OwnerConflict(
                offset_error_code,
                {
                    "recovery_owner": "agent",
                    "path": ["offset"],
                    "message": "offset splits a multi-byte UTF-8 character.",
                },
            ) from error
        return None, 0, True
