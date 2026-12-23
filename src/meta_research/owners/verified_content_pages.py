"""Bounded byte-page reads directly on the opened file descriptor.

Managed immutable objects verify `st_size == expected_size` via a single `fstat`
and seek directly to `offset` to read only the requested `limit` window (zero
per-page full-file SHA-256 re-hashing and zero before/after `fstat` shells).
Live `linked_local` files read directly against their current `fstat` size so
in-place researcher additions or edits remain readable without false drift errors.
"""
from __future__ import annotations

import os

from meta_research.owners.common import OwnerConflict


class VerifiedContentPages:
    """Seek-direct bounded page reader over an opened regular file descriptor."""

    @staticmethod
    def stat_size(source, entry, *, enforce_expected_size: bool = True) -> int:
        actual_size = os.fstat(source.fileno()).st_size
        if enforce_expected_size and actual_size != int(entry["size"]):
            raise OwnerConflict("content_drifted")
        return actual_size

    def read_page(self, source, path, entry, offset, limit) -> bytes:
        expected_size = int(entry["size"])
        actual_size = os.fstat(source.fileno()).st_size
        if actual_size != expected_size:
            raise OwnerConflict("content_drifted")
        if offset > expected_size:
            raise OwnerConflict("content_offset_invalid")
        if limit == 0 or offset == expected_size:
            return b""
        source.seek(offset)
        data = source.read(limit)
        expected_len = min(limit, expected_size - offset)
        if len(data) != expected_len:
            raise OwnerConflict("content_drifted")
        return data

    def read_live_page(self, source, offset, limit) -> tuple[bytes, int]:
        actual_size = os.fstat(source.fileno()).st_size
        if offset > actual_size:
            raise OwnerConflict("content_offset_invalid")
        if limit == 0 or offset == actual_size:
            return b"", actual_size
        source.seek(offset)
        data = source.read(limit)
        return data, actual_size
