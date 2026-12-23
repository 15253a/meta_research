"""One job-scoped grant for the recorder, over the resident Owner gateway."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from secrets import compare_digest
from threading import Lock

from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.research_pagination import DEFAULT_BYTE_PAGE_LIMIT, MAX_BYTE_PAGE_LIMIT
from meta_research.semantic_mcp import McpConnection, SemanticMcpError, SemanticOperation

READ_SOURCE = "recorder_sources.read"
PAGE_BYTES = DEFAULT_BYTE_PAGE_LIMIT
MAX_PAGE_BYTES = MAX_BYTE_PAGE_LIMIT


@dataclass
class _ReadGrant:
    connection: McpConnection
    basis: dict
    documents: dict[tuple[str, str], bytes] = field(default_factory=dict)
    lock: Lock = field(default_factory=Lock)


class RecorderChannels:
    def __init__(self):
        self.gateway = self.reader = self.url = None
        self._active = None

    @property
    def operation(self):
        return SemanticOperation(
            READ_SOURCE,
            "research_recorder",
            "Read a UTF-8 byte page of the requested node's original JSON source at its observed version "
            f"(default {PAGE_BYTES} bytes, max {MAX_PAGE_BYTES} bytes). "
            "Continue with next_offset until null. A missing or changed source is not an empty stage.",
            self._read,
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "node_key": {"type": "string", "minLength": 1},
                    "source_ref": {"type": "string", "minLength": 1},
                    "offset": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "minimum": 4, "maximum": MAX_PAGE_BYTES},
                },
                "required": ["node_key", "source_ref"],
            },
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "node_key": {"type": "string"},
                    "source_ref": {"type": "string"},
                    "text": {"type": "string"},
                    "offset": {"type": "integer"},
                    "next_offset": {"type": ["integer", "null"]},
                },
                "required": [
                    "node_key",
                    "source_ref",
                    "text",
                    "offset",
                    "next_offset",
                ],
            },
            unavailable_reason=self._unavailable,
        )

    @contextmanager
    def grant(self, job_ref, basis, native):
        if self.url is None or self.gateway is None or self.reader is None:
            raise SemanticMcpError("timeline_summary_reader_unavailable")
        # The recorder service already serializes provider calls.
        if self._active is not None:
            raise SemanticMcpError("timeline_summary_reader_busy")
        connection, _ = self.gateway.issue_channel(
            run_ref=job_ref,
            attempt_ref=job_ref,
            root_session_ref=native or job_ref,
            fence_ref=job_ref,
            capability_binding_hash=canonical_hash(basis),
            operation_ids=(READ_SOURCE,),
            root_kind=None,
            phase="research_recorder",
        )
        self._active = _ReadGrant(connection, basis)
        try:
            yield connection
        finally:
            self._active = None
            self.gateway.revoke_channel(connection.token)

    def is_current(self, token):
        active = self._active
        return bool(active and token and compare_digest(active.connection.token.encode(), token.encode()))

    def _unavailable(self, context):
        active = self._active
        return None if active and context.channel_grant_ref == active.connection.grant_ref else "not_granted"

    def _read(self, context, arguments):
        active = self._active
        if not active or active.connection.grant_ref != context.channel_grant_ref:
            raise SemanticMcpError("capability_unavailable")
        basis = active.basis
        ref = arguments["source_ref"]
        node = next((node for node in basis["nodes"] if node["node_key"] == arguments["node_key"]), None)
        source = (
            next(
                (
                    s
                    for s in node["sources"]
                    if s["ref"] == ref and s.get("binding", {}).get("kind") != "gap"
                ),
                None,
            )
            if node
            else None
        )
        if source is None:
            raise SemanticMcpError("capability_unavailable")
        # Keep the validated JSON in this grant so every page slices the same text.
        key = (ref, canonical_hash(source["binding"]))
        with active.lock:
            serialized = active.documents.get(key)
            if serialized is None:
                try:
                    body = self.reader.read_source(basis["quest_ref"], node, ref)
                except OwnerConflict as error:
                    raise SemanticMcpError(error.code, error.details) from error
                serialized = active.documents[key] = canonical_json(body).encode("utf-8")
        total = len(serialized)
        offset = arguments.get("offset", 0)
        if offset >= total:
            raise SemanticMcpError("content_offset_invalid", {
                "path": ["offset"], "maximum": total - 1,
                "message": "offset is beyond this source.",
                "correction": "Use 0 or the previous page's next_offset.",
            })
        if offset > 0 and (serialized[offset] & 0xC0) == 0x80:
            raise SemanticMcpError("content_offset_invalid", {
                "path": ["offset"],
                "message": "offset splits a UTF-8 character.",
                "correction": "Use 0 or the previous page's next_offset.",
            })
        page_limit = arguments.get("limit", PAGE_BYTES)
        end = min(offset + page_limit, total)
        while end > offset and end < total and (serialized[end] & 0xC0) == 0x80:
            end -= 1
        chunk = serialized[offset:end].decode("utf-8")
        return {
            "node_key": node["node_key"],
            "source_ref": ref,
            "text": chunk,
            "offset": offset,
            "next_offset": None if end == total else end,
        }
