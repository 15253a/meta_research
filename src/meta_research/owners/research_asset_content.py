"""Bounded exact asset pages and single-layer directory listings owned by RM.

Managed objects read directly via single `fstat + seek(offset)` without per-page
full-file SHA-256 re-hashing. Managed directories within `<= 256 MiB` and
`<= 20,000` files and single binary files (exempt from the 256 MiB directory cap)
materialize read-only `os.link` hardlink views under `<data-root>/run/content-views/`.
`linked_local` assets pass through real host paths directly with zero caching and
read live bytes against current `fstat` size.
"""
from __future__ import annotations

from collections.abc import Sequence
import mimetypes
from pathlib import Path, PurePosixPath

from meta_research.content_selection import selection_path as normalize_selection_path
from meta_research.errors import ContractViolation
from meta_research.owners import content_views as _content_views_module
from meta_research.owners.common import OwnerConflict
from meta_research.owners.content_views import (
    ContentViewCache,
    default_content_views_root,
    view_key_for_directory,
    view_key_for_file,
)
from meta_research.owners.verified_content_pages import VerifiedContentPages
from meta_research.paths import join_logical_relative_path
from meta_research.research_pagination import (
    DEFAULT_BYTE_PAGE_LIMIT,
    DEFAULT_LIST_PAGE_LIMIT,
    MAX_LIST_PAGE_LIMIT,
    binary_byte_page,
    canonical_reader,
    decode_utf8_window,
    is_explicit_binary_media_type,
    page_envelope,
    text_byte_page,
)

_BINARY_PEEK_BYTES = 8192


def _has_managed_custody(custodies) -> bool:
    return any(custody.custody_mode == "managed" for custody in custodies)


def _directory_set(entries, directories) -> set[str]:
    result = set(directories)
    for entry in entries:
        path = entry["path"] if isinstance(entry, dict) else entry.path
        parent = PurePosixPath(path).parent
        while parent != PurePosixPath("."):
            result.add(parent.as_posix())
            parent = parent.parent
    return result


def validate_single_file_entry_path(logical_name: str, entry_path: object) -> None:
    if entry_path is None:
        return
    if type(entry_path) is str and entry_path == logical_name:
        return
    raise ContractViolation(
        "input.invalid",
        path="entry_path",
        expected=logical_name,
        message=(
            f"Single-file asset accepts entry_path omitted or '{logical_name}'."
        ),
    )


def _resolve_linked_local_directory(row, custodies, rel_path: str | None) -> Path | None:
    from meta_research.owners.research_memory import _receipt_bound_asset_sources

    for source in _receipt_bound_asset_sources(row, custodies):
        try:
            if source.is_symlink() or not source.is_dir():
                continue
            root = source.resolve(strict=True)
            if not rel_path:
                return root
            current = root
            for part in rel_path.split("/"):
                current = current / part
                if current.is_symlink():
                    current = None
                    break
            if current is None:
                continue
            resolved = current.resolve(strict=True)
            if resolved.is_relative_to(root) and resolved.is_dir():
                return resolved
        except OSError:
            continue
    return None


class AssetContentPageReader:
    """Single-source-of-truth RM reader for asset files, directories, and selections."""

    def __init__(
        self,
        object_store: Path,
        receipt_verifier,
        *,
        content_views: ContentViewCache | None = None,
    ):
        self._object_store = object_store
        self._receipt_verifier = receipt_verifier
        self._pages = VerifiedContentPages()
        if content_views is not None:
            self._content_views = content_views
        else:
            self._content_views = getattr(receipt_verifier, "_content_views", None) or ContentViewCache(
                default_content_views_root(object_store)
            )

    def _entry_candidates(self, row, custodies, manifest, entry) -> list[tuple[Path, bool]]:
        from meta_research.owners.research_memory import (
            _asset_entry_sources,
            _managed_asset_object_path,
            _managed_object_candidate,
        )

        managed_candidate: Path | None = None
        if _has_managed_custody(custodies):
            object_path = entry.get("object_path")
            if not isinstance(object_path, str):
                object_path = _managed_asset_object_path(str(entry["sha256"]))
            try:
                managed_candidate = _managed_object_candidate(self._object_store, object_path)
            except (OSError, OwnerConflict):
                managed_candidate = None
        candidates: list[tuple[Path, bool]] = []
        seen: set[Path] = set()
        for candidate in _asset_entry_sources(self._object_store, row, custodies, manifest, entry):
            if candidate in seen:
                continue
            seen.add(candidate)
            is_managed = managed_candidate is not None and candidate == managed_candidate
            candidates.append((candidate, is_managed))
        return candidates

    def _read_entry_window(
        self, row, custodies, manifest, entry, offset: int, limit: int
    ) -> tuple[bytes, int, Path, bool]:
        from meta_research.owners.research_memory import _open_asset_regular_file

        enforce_size = _has_managed_custody(custodies)
        drifted = False
        for candidate, is_managed in self._entry_candidates(row, custodies, manifest, entry):
            try:
                with _open_asset_regular_file(candidate, "content_unavailable") as source:
                    if enforce_size:
                        raw = self._pages.read_page(source, candidate, entry, offset, limit)
                        return raw, int(entry["size"]), candidate, is_managed
                    raw, actual_size = self._pages.read_live_page(source, offset, limit)
                    return raw, actual_size, candidate, False
            except OSError:
                continue
            except OwnerConflict as error:
                if error.code == "content_drifted":
                    drifted = True
                elif error.code not in {"content_unavailable", "asset_source_entry_unsupported"}:
                    raise
                continue
        raise OwnerConflict("content_drifted" if drifted else "content_unavailable")

    def _stat_entry_size(
        self, row, custodies, manifest, entry, offset: int
    ) -> tuple[int, Path, bool]:
        from meta_research.owners.research_memory import _open_asset_regular_file

        enforce_size = _has_managed_custody(custodies)
        drifted = False
        for candidate, is_managed in self._entry_candidates(row, custodies, manifest, entry):
            try:
                with _open_asset_regular_file(candidate, "content_unavailable") as source:
                    actual_size = self._pages.stat_size(
                        source, entry, enforce_expected_size=enforce_size
                    )
                    if offset > actual_size:
                        raise OwnerConflict("content_offset_invalid")
                    return actual_size, candidate, is_managed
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
        raw, _size, _candidate, _is_managed = self._read_entry_window(
            row, custodies, manifest, entry, offset, limit
        )
        return raw

    def read_page(self, memory_ref: str, *, entry_path=None, offset=0, limit=None):
        source = self._receipt_verifier._asset_export_source(memory_ref)
        return self._read_verified_page(memory_ref, source, entry_path=entry_path, offset=offset, limit=limit)

    def _build_single_layer_directory_page(
        self,
        *,
        row,
        custodies,
        manifest: dict[str, object],
        scope_entries: Sequence,
        scope_directories: Sequence[str],
        source_ref: str,
        version_ref: str,
        view_base_ref: str,
        selection_path: str | None,
        include_selection_path_in_reader: bool,
        entry_path: str | None,
        offset: int,
        limit: int | None,
    ) -> dict[str, object]:
        count = DEFAULT_LIST_PAGE_LIMIT if limit is None else min(limit, MAX_LIST_PAGE_LIMIT)
        prefix = "" if entry_path is None else f"{entry_path}/"

        direct_dirs: dict[str, int] = {}
        direct_files: list[tuple[str, int]] = []
        subtree_dirs: set[str] = set()
        subtree_files: list[tuple[str, str, int]] = []  # (rel_to_entry_path, scope_path, size)
        subtree_bytes = 0

        for directory in scope_directories:
            if entry_path is None:
                subtree_dirs.add(directory)
                direct_dirs.setdefault(directory.split("/", 1)[0], 0)
            elif directory.startswith(prefix):
                rel_dir = directory[len(prefix):]
                subtree_dirs.add(rel_dir)
                direct_dirs.setdefault(prefix + rel_dir.split("/", 1)[0], 0)

        for entry in scope_entries:
            scope_path = entry["path"] if isinstance(entry, dict) else entry.path
            size = int(entry["size"] if isinstance(entry, dict) else entry.size)
            if entry_path is not None and not scope_path.startswith(prefix):
                continue
            rel = scope_path if entry_path is None else scope_path[len(prefix):]
            subtree_files.append((rel, scope_path, size))
            subtree_bytes += size
            if "/" not in rel:
                direct_files.append((scope_path, size))
            else:
                top_name = rel.split("/", 1)[0]
                dir_key = top_name if entry_path is None else f"{prefix}{top_name}"
                direct_dirs[dir_key] = direct_dirs.get(dir_key, 0) + size
                parent = PurePosixPath(rel).parent
                while parent != PurePosixPath("."):
                    subtree_dirs.add(parent.as_posix())
                    parent = parent.parent

        ordered: list[tuple[str, str, int]] = [
            ("directory", dir_path, dir_size)
            for dir_path, dir_size in sorted(direct_dirs.items(), key=lambda item: item[0])
        ] + [
            ("file", file_path, file_size)
            for file_path, file_size in sorted(direct_files, key=lambda item: item[0])
        ]
        total = len(ordered)
        page_slice = ordered[offset : offset + count]
        next_offset = offset + len(page_slice) if page_slice and offset + len(page_slice) < total else None

        has_managed = _has_managed_custody(custodies)
        access_path: str | None = None
        omitted_reason: str | None = None
        custody_label: str | None = None

        if has_managed:
            max_bytes = _content_views_module.CONTENT_VIEW_MAX_BYTES
            max_files = _content_views_module.CONTENT_VIEW_MAX_FILES
            if subtree_bytes > max_bytes or len(subtree_files) > max_files:
                access_path = None
                omitted_reason = "subtree_exceeds_limit"
            else:
                manifest_by_path = {str(item["path"]): item for item in manifest["entries"]}
                mat_files: list[tuple[str, Path, bool]] = []
                for rel_path, scope_path, _size in subtree_files:
                    parent_path = (
                        join_logical_relative_path(selection_path, scope_path).as_posix()
                        if selection_path is not None
                        else scope_path
                    )
                    manifest_entry = manifest_by_path.get(parent_path)
                    if manifest_entry is None:
                        raise OwnerConflict("content_unavailable")
                    candidates = self._entry_candidates(row, custodies, manifest, manifest_entry)
                    if not candidates:
                        raise OwnerConflict("content_unavailable")
                    src_path, is_managed_src = candidates[0]
                    mat_files.append((rel_path, src_path, is_managed_src))
                view_key = view_key_for_directory(view_base_ref, entry_path)
                view_dir = self._content_views.materialize_directory(
                    view_key=view_key,
                    files=mat_files,
                    directories=sorted(subtree_dirs),
                    subtree_bytes=subtree_bytes,
                )
                access_path = str(view_dir)
        else:
            custody_label = "linked_local"
            joined = join_logical_relative_path(selection_path, entry_path)
            host_rel = joined.as_posix() if joined.parts else None
            host_dir = _resolve_linked_local_directory(row, custodies, host_rel)
            access_path = str(host_dir) if host_dir is not None else None

        items: list[dict[str, object]] = []
        for child_kind, child_path, child_size in page_slice:
            child_rel_name = child_path[len(prefix):]
            child_access_path: str | None = None
            if access_path is not None:
                candidate = Path(access_path) / child_rel_name
                if has_managed:
                    child_access_path = str(candidate)
                elif not candidate.is_symlink() and candidate.exists():
                    child_access_path = str(candidate)
            reader_args: dict[str, object] = {
                "source_ref": source_ref,
                "version_ref": version_ref,
                "entry_path": child_path,
            }
            if include_selection_path_in_reader:
                reader_args["selection_path"] = selection_path
            items.append(
                {
                    "kind": child_kind,
                    "path": child_path,
                    "size": child_size,
                    "access_path": child_access_path,
                    "reader": canonical_reader("research_memory.content.read", reader_args),
                }
            )

        extra: dict[str, object] = {
            "kind": "directory",
            "source_ref": source_ref,
            "version_ref": version_ref,
            "asset_ref": row.asset_ref,
            "entry_path": entry_path,
            "subtree_bytes": subtree_bytes,
            "access_path": access_path,
        }
        if omitted_reason is not None:
            extra["access_path_omitted_reason"] = omitted_reason
        if custody_label is not None:
            extra["custody"] = custody_label
        return page_envelope(
            items=items,
            total=total,
            offset=offset,
            limit=count,
            next_offset=next_offset,
            **extra,
        )

    def _read_file_page(
        self,
        *,
        row,
        custodies,
        manifest: dict[str, object],
        entry: dict[str, object],
        is_single_file_asset: bool,
        source_ref: str,
        version_ref: str,
        view_base_ref: str,
        file_view_entry_key: str | None,
        response_entry_path: str | None,
        offset: int,
        limit: int | None,
    ) -> dict[str, object]:
        has_managed = _has_managed_custody(custodies)
        custody_extra = {} if has_managed else {"custody": "linked_local"}
        guessed_media = mimetypes.guess_type(entry["path"])[0]
        if not guessed_media and is_single_file_asset:
            guessed_media = getattr(row, "media_type", None) or "application/octet-stream"

        if is_explicit_binary_media_type(guessed_media, entry["path"]):
            total_bytes, candidate, is_managed_source = self._stat_entry_size(
                row, custodies, manifest, entry, offset
            )
            if has_managed:
                view_key = view_key_for_file(view_base_ref, file_view_entry_key)
                materialized = self._content_views.materialize_binary_file(
                    view_key=view_key,
                    filename=PurePosixPath(str(entry["path"])).name,
                    source=candidate,
                    file_size=total_bytes,
                    allow_hardlink=is_managed_source,
                )
                access_path: str | None = str(materialized)
            else:
                access_path = str(candidate)
            return binary_byte_page(
                source_ref=source_ref,
                entry_path=response_entry_path,
                media_type=guessed_media or "application/octet-stream",
                total_bytes=total_bytes,
                access_path=access_path,
                kind="file",
                version_ref=version_ref,
                asset_ref=row.asset_ref,
                **custody_extra,
            )

        byte_limit = DEFAULT_BYTE_PAGE_LIMIT if limit is None else limit
        read_len = max(byte_limit, _BINARY_PEEK_BYTES) if offset == 0 else max(byte_limit, 4)
        raw, total_bytes, candidate, is_managed_source = self._read_entry_window(
            row, custodies, manifest, entry, offset, read_len
        )
        data = raw[:byte_limit]
        peek = raw
        decoded_text, consumed, is_binary = decode_utf8_window(
            data,
            offset=offset,
            limit=byte_limit,
            total_bytes=total_bytes,
            peek=peek,
            media_type=guessed_media,
            entry_path=entry["path"],
        )
        if is_binary:
            if has_managed:
                view_key = view_key_for_file(view_base_ref, file_view_entry_key)
                materialized = self._content_views.materialize_binary_file(
                    view_key=view_key,
                    filename=PurePosixPath(str(entry["path"])).name,
                    source=candidate,
                    file_size=total_bytes,
                    allow_hardlink=is_managed_source,
                )
                access_path = str(materialized)
            else:
                access_path = str(candidate)
            return binary_byte_page(
                source_ref=source_ref,
                entry_path=response_entry_path,
                media_type=guessed_media or "application/octet-stream",
                total_bytes=total_bytes,
                access_path=access_path,
                kind="file",
                version_ref=version_ref,
                asset_ref=row.asset_ref,
                **custody_extra,
            )

        complete = (total_bytes == 0 and offset == 0) or (offset + consumed >= total_bytes)
        next_offset = None if complete else offset + consumed
        text_access_path = None if has_managed else str(candidate)
        return text_byte_page(
            source_ref=source_ref,
            entry_path=response_entry_path,
            text=decoded_text or "",
            offset=offset,
            next_offset=next_offset,
            total_bytes=total_bytes,
            complete=complete,
            access_path=text_access_path,
            kind="file",
            version_ref=version_ref,
            asset_ref=row.asset_ref,
            **custody_extra,
        )

    def _read_verified_page(self, memory_ref: str, verified_source, *, entry_path=None, offset=0, limit=None):
        """Read an accepted RM asset directory or file without leaking internal hashes."""
        self._validate_offset_limit(offset, limit, min_limit=1)
        description, row, custodies, manifest = verified_source
        entries = manifest["entries"]

        if description.kind == "directory":
            normalized_entry_path: str | None = None
            if entry_path is not None:
                try:
                    normalized_entry_path = normalize_selection_path(entry_path)
                except OwnerConflict as error:
                    raise OwnerConflict("content_entry_invalid") from error
            dir_set = _directory_set(description.entries, description.directories)
            if normalized_entry_path is None or normalized_entry_path in dir_set:
                return self._build_single_layer_directory_page(
                    row=row,
                    custodies=custodies,
                    manifest=manifest,
                    scope_entries=description.entries,
                    scope_directories=description.directories,
                    source_ref=memory_ref,
                    version_ref=memory_ref,
                    view_base_ref=memory_ref,
                    selection_path=None,
                    include_selection_path_in_reader=False,
                    entry_path=normalized_entry_path,
                    offset=offset,
                    limit=limit,
                )
            entry = self._select_manifest_entry(entries, normalized_entry_path)
            return self._read_file_page(
                row=row,
                custodies=custodies,
                manifest=manifest,
                entry=entry,
                is_single_file_asset=False,
                source_ref=memory_ref,
                version_ref=memory_ref,
                view_base_ref=memory_ref,
                file_view_entry_key=normalized_entry_path,
                response_entry_path=entry["path"],
                offset=offset,
                limit=limit,
            )

        # Single-file asset: accept None or exact logical filename; reject others as input.invalid.
        entry = entries[0]
        validate_single_file_entry_path(str(entry["path"]), entry_path)
        return self._read_file_page(
            row=row,
            custodies=custodies,
            manifest=manifest,
            entry=entry,
            is_single_file_asset=True,
            source_ref=memory_ref,
            version_ref=memory_ref,
            view_base_ref=memory_ref,
            file_view_entry_key=None,
            response_entry_path=entry["path"],
            offset=offset,
            limit=limit,
        )
