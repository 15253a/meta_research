"""Bounded exact asset pages owned by RM, without exporting original custody."""
from __future__ import annotations

from dataclasses import asdict
import mimetypes
from pathlib import Path

from meta_research.owners.common import OwnerConflict
from meta_research.owners.verified_content_pages import VerifiedContentPages
from meta_research.research_pagination import (
    DEFAULT_BYTE_PAGE_LIMIT,
    DEFAULT_LIST_PAGE_LIMIT,
    MAX_LIST_PAGE_LIMIT,
    binary_byte_page,
    canonical_reader,
    decode_utf8_window,
    page_envelope,
    text_byte_page,
)


class AssetContentPageReader:
    """Read each page from bytes verified against the accepted manifest.

    Every page revalidates RM metadata and receipts and opens the actual source.
    Verification and page collection share one read of the selected file on
    that descriptor. No metadata signature authorizes reuse of old checks.
    """

    def __init__(self, object_store: Path, receipt_verifier):
        self._object_store = object_store
        self._receipt_verifier = receipt_verifier
        self._pages = VerifiedContentPages()

    def _read_entry_bytes(self, row, custodies, manifest, entry, offset: int, limit: int) -> tuple[bytes, Path]:
        from meta_research.owners.research_memory import (
            _asset_entry_sources,
            _open_asset_regular_file,
        )

        drifted = False
        attempted = set()
        for candidate in _asset_entry_sources(self._object_store, row, custodies, manifest, entry):
            # A receipt and a custody row can name the same original. Once it
            # drifts, reopening it in this read must not hide that observation.
            if candidate in attempted:
                continue
            attempted.add(candidate)
            try:
                with _open_asset_regular_file(candidate, "content_unavailable") as source:
                    raw = self._pages.read_page(source, candidate, entry, offset, limit)
                return raw, candidate
            except OSError:
                continue
            except OwnerConflict as error:
                if error.code == "content_drifted":
                    drifted = True
                elif error.code not in {"content_unavailable", "asset_source_entry_unsupported"}:
                    raise
                continue
        raise OwnerConflict("content_drifted" if drifted else "content_unavailable")

    @staticmethod
    def _validate_offset_limit(offset: int, limit: int | None, *, min_limit: int = 1) -> None:
        if type(offset) is not int or offset < 0 or (
            limit is not None and (type(limit) is not int or not min_limit <= limit <= 65536)
        ):
            raise OwnerConflict("content_page_invalid")

    @staticmethod
    def _select_manifest_entry(entries, entry_path):
        selected = [entry for entry in entries if entry_path is None or entry["path"] == entry_path]
        if len(selected) != 1:
            raise OwnerConflict("content_entry_invalid")
        return selected[0]

    def read_verified_bytes(self, memory_ref: str, *, entry_path=None, offset=0, limit=1) -> bytes:
        self._validate_offset_limit(offset, limit, min_limit=0)
        source = self._receipt_verifier._asset_export_source(memory_ref)
        description, row, custodies, manifest = source
        entry = self._select_manifest_entry(
            () if (entry_path is None and description.kind == "directory") else manifest["entries"],
            entry_path,
        )
        raw, _candidate = self._read_entry_bytes(row, custodies, manifest, entry, offset, limit)
        return raw

    def read_page(self, memory_ref: str, *, entry_path=None, offset=0, limit=None):
        source = self._receipt_verifier._asset_export_source(memory_ref)
        return self._read_verified_page(memory_ref, source, entry_path=entry_path, offset=offset, limit=limit)

    def _read_verified_page(self, memory_ref: str, verified_source, *, entry_path=None, offset=0, limit=None):
        """Use the same verified RM source when a selection has already resolved it."""
        from meta_research.owners.research_memory import (
            _accepted_asset, _asset_entry_sources,
        )

        self._validate_offset_limit(offset, limit, min_limit=1)
        # No snapshot/byte cache participates in this immutable receipt check.
        description, row, custodies, manifest = verified_source
        binding = _accepted_asset(row, custodies).as_binding().as_dict()
        entries = manifest["entries"]
        if entry_path is None and description.kind == "directory":
            count = DEFAULT_LIST_PAGE_LIMIT if limit is None else min(limit, MAX_LIST_PAGE_LIMIT)
            slice_entries = description.entries[offset:offset + count]
            dir_entries = []
            for item in slice_entries:
                item_dict = asdict(item)
                acc = next(
                    (
                        str(candidate)
                        for candidate in _asset_entry_sources(
                            self._object_store, row, custodies, manifest, item_dict
                        )
                        if candidate.exists()
                    ),
                    None,
                )
                dir_entries.append(
                    {
                        "kind": "file",
                        "path": item.path,
                        "size": item.size,
                        "access_path": acc,
                        "reader": canonical_reader(
                            "research_memory.content.read",
                            {
                                "source_ref": memory_ref,
                                "version_ref": memory_ref,
                                "entry_path": item.path,
                            },
                        ),
                    }
                )
            total = len(description.entries)
            next_offset = offset + len(dir_entries) if dir_entries and offset + len(dir_entries) < total else None
            return page_envelope(
                items=dir_entries,
                entries=dir_entries,
                total=total,
                offset=offset,
                limit=count,
                next_offset=next_offset,
                kind="directory",
                source_ref=memory_ref,
                version_ref=memory_ref,
                asset_ref=row.asset_ref,
                asset_binding=binding,
                content_hash=description.content_hash,
                manifest_hash=description.manifest_hash,
                offset_unit="entries",
            )
        entry = self._select_manifest_entry(entries, entry_path)
        byte_limit = DEFAULT_BYTE_PAGE_LIMIT if limit is None else limit
        raw, candidate = self._read_entry_bytes(row, custodies, manifest, entry, offset, max(byte_limit, 4))
        data = raw[:byte_limit]
        peek = raw
        guessed_media = mimetypes.guess_type(entry["path"])[0]
        if not guessed_media and entry_path is None and description.kind == "file":
            guessed_media = getattr(row, "media_type", None) or "application/octet-stream"
        decoded_text, consumed, is_binary = decode_utf8_window(
            data,
            offset=offset,
            limit=byte_limit,
            total_bytes=entry["size"],
            peek=peek,
            media_type=guessed_media,
            entry_path=entry["path"],
        )
        if is_binary:
            return binary_byte_page(
                source_ref=memory_ref,
                entry_path=entry["path"],
                media_type=guessed_media or "application/octet-stream",
                total_bytes=entry["size"],
                access_path=str(candidate),
                kind="file",
                version_ref=memory_ref,
                asset_ref=row.asset_ref,
                asset_binding=binding,
                content_hash=description.content_hash,
                entry_hash=entry["sha256"],
                custody_modes=[custody.custody_mode for custody in custodies],
            )
        complete = (entry["size"] == 0 and offset == 0) or (offset + consumed >= entry["size"])
        next_offset = None if complete else offset + consumed
        return text_byte_page(
            source_ref=memory_ref,
            entry_path=entry["path"],
            text=decoded_text or "",
            offset=offset,
            next_offset=next_offset,
            total_bytes=entry["size"],
            complete=complete,
            access_path=str(candidate),
            kind="file",
            version_ref=memory_ref,
            asset_ref=row.asset_ref,
            asset_binding=binding,
            content_hash=description.content_hash,
            entry_hash=entry["sha256"],
            custody_modes=[custody.custody_mode for custody in custodies],
            offset_unit="utf8_bytes",
        )
