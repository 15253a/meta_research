"""Bind discovery continuations to the query and its existing Owner facts.

No stored cursor or historical cache: callers read revision identities and the
page in one Owner snapshot. Unrelated scopes do not invalidate continuation.
"""
from __future__ import annotations

import base64
import binascii
import json
import re

from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json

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
                "correction": "Restart from the first page without cursor.",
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
    encoded = base64.urlsafe_b64encode(canonical_json(payload).encode("utf-8")).decode("ascii").rstrip("=")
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
                "correction": "Restart from the first page without cursor.",
            },
        )
    raw_token = cursor[len(_CURSOR_PREFIX) :]
    if not raw_token or _CURSOR_TOKEN_RE.fullmatch(raw_token) is None:
        raise OwnerConflict(
            "research_cursor_invalid",
            {
                "recovery_owner": "agent",
                "path": ["cursor"],
                "message": "Pagination cursor contains invalid characters.",
                "correction": "Restart from the first page without cursor.",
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
                "correction": "Restart from the first page without cursor.",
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
                "correction": "Restart from the first page without cursor.",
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
    current = canonical_hash({"scope": scope, "owner_revision": revision})
    effective_revision = query_revision
    if cursor is not None:
        decoded = decode_page_cursor(cursor)
        cursor_revision = decoded.get("query_revision")
        if cursor_revision is not None:
            if effective_revision is not None and effective_revision != cursor_revision:
                raise OwnerConflict(
                    "research_query_changed",
                    {
                        "recovery_owner": "agent",
                        "path": ["cursor"],
                        "message": "The cursor revision conflicts with query_revision.",
                        "correction": "Restart at offset=0 without cursor or query_revision.",
                    },
                )
            effective_revision = cursor_revision
    if require_revision and offset and effective_revision is None:
        raise OwnerConflict(
            "research_query_revision_required",
            {
                "recovery_owner": "agent",
                "path": ["query_revision"],
                "message": "A continuation needs the first page query_revision.",
                "correction": "Keep that query_revision, filters and limit; otherwise restart at offset=0.",
            },
        )
    if effective_revision is not None and effective_revision != current:
        raise OwnerConflict(
            "research_query_changed",
            {
                "recovery_owner": "agent",
                "path": ["offset"],
                "message": "The query or source revision no longer matches.",
                "correction": "Restart at offset=0 without query_revision; use the new page revision for continuation.",
            },
        )
    return current


def page_state(items, next_offset, *, offset=0, query=""):
    # A filtered scan can have an empty intermediate page. A later empty page
    # cannot establish that earlier pages contained no matching research.
    state = (
        "matches"
        if items
        else "page_pending"
        if next_offset is not None
        else "exhausted"
        if offset
        else "no_match"
        if query
        else "no_records"
    )
    return {"result_state": state, "scan_complete": next_offset is None}
