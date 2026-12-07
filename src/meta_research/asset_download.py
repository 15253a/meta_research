"""Exact asset downloads staged on service storage, with bounded-memory I/O."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
import mimetypes
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
import stat
from tempfile import TemporaryDirectory
from urllib.parse import quote
import zipfile

from fastapi import HTTPException
from fastapi.responses import FileResponse, Response

from meta_research.owners.common import OwnerConflict

LOGGER = logging.getLogger(__name__)
_cleanup_tasks: set[asyncio.Task] = set()


@dataclass
class _PreparedDownload:
    temporary: TemporaryDirectory
    path: Path
    file_name: str
    media_type: str

    def close(self) -> None:
        self.temporary.cleanup()


def _validate_download_entry_path(entry_path: str) -> str:
    if (
        not isinstance(entry_path, str)
        or not entry_path
        or entry_path != entry_path.strip()
        or entry_path.startswith("/")
        or "\\" in entry_path
        or "\x00" in entry_path
        or PureWindowsPath(entry_path).is_absolute()
    ):
        raise OwnerConflict("asset_download_path_invalid")
    parts = entry_path.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise OwnerConflict("asset_download_path_invalid")
    return entry_path


def _prepare_download(
    memory,
    memory_ref: str,
    root: Path,
    *,
    entry_path: str | None = None,
) -> _PreparedDownload:
    if any(path.is_symlink() for path in (root, *root.parents)):
        raise OwnerConflict("asset_export_destination_invalid")
    validated_entry = None if entry_path is None else _validate_download_entry_path(entry_path)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = TemporaryDirectory(prefix="download-", dir=root)
    try:
        if validated_entry is not None:
            description = memory.describe_asset_export(memory_ref)
            if description.kind == "file":
                single_paths = {description.file_name} | {
                    entry.path for entry in description.entries
                } | {
                    PurePosixPath(entry.path).name for entry in description.entries
                }
                if validated_entry not in single_paths:
                    raise OwnerConflict("asset_download_path_invalid")
                validated_entry = None
            else:
                if description.kind != "directory":
                    raise OwnerConflict("asset_download_path_invalid")
                entry_paths = {entry.path for entry in description.entries}
                if validated_entry in entry_paths:
                    exported_file = memory.export_asset_entry(
                        memory_ref,
                        Path(temporary.name) / "content",
                        entry_path=validated_entry,
                    )
                    if (
                        exported_file.is_symlink()
                        or not exported_file.is_file()
                        or not exported_file.resolve().is_relative_to(Path(temporary.name).resolve())
                    ):
                        raise OwnerConflict("asset_export_destination_invalid")
                    file_name = PurePosixPath(validated_entry).name
                    media_type = mimetypes.guess_type(file_name)[0] or "application/octet-stream"
                    return _PreparedDownload(temporary, exported_file, file_name, media_type)
                if validated_entry in set(description.directories):
                    prefix = validated_entry + "/"
                    archive_path = Path(temporary.name) / "content.zip"
                    sub_dirs = [d for d in description.directories if d == validated_entry or d.startswith(prefix)]
                    sub_entries = [e for e in description.entries if e.path.startswith(prefix)]
                    with zipfile.ZipFile(
                        archive_path, "w", compression=zipfile.ZIP_STORED, allowZip64=True
                    ) as archive:
                        for directory in sub_dirs:
                            rel_dir = "." if directory == validated_entry else directory[len(prefix):]
                            if rel_dir != ".":
                                info = zipfile.ZipInfo(rel_dir + "/", date_time=(1980, 1, 1, 0, 0, 0))
                                info.create_system = 3
                                info.external_attr = (stat.S_IFDIR | 0o700) << 16
                                archive.writestr(info, b"")
                        for idx, entry in enumerate(sub_entries):
                            exported_entry = memory.export_asset_entry(
                                memory_ref,
                                Path(temporary.name) / f"content-{idx}",
                                entry_path=entry.path,
                            )
                            try:
                                rel_entry = entry.path[len(prefix):]
                                info = zipfile.ZipInfo(rel_entry, date_time=(1980, 1, 1, 0, 0, 0))
                                info.create_system = 3
                                info.external_attr = 0o600 << 16
                                info.file_size = entry.size
                                with exported_entry.open("rb") as source:
                                    with archive.open(info, "w", force_zip64=entry.size >= zipfile.ZIP64_LIMIT) as output:
                                        shutil.copyfileobj(source, output, length=1024 * 1024)
                            finally:
                                exported_entry.unlink(missing_ok=True)
                    return _PreparedDownload(
                        temporary,
                        archive_path,
                        PurePosixPath(validated_entry).name + ".zip",
                        "application/zip",
                    )
                raise OwnerConflict("asset_export_entry_not_found")
        exported = memory.export_asset(memory_ref, Path(temporary.name) / "content")
        description = exported.description
        if description.kind == "file":
            return _PreparedDownload(temporary, exported.path,
                                     description.file_name, description.media_type)
        archive_path = Path(temporary.name) / "content.zip"
        # Write each member through a bounded copy. ZIP64 supports a retained
        # file or corpus above 4 GiB; explicit directory entries retain empties.
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_STORED,
                             allowZip64=True) as archive:
            for directory in description.directories:
                info = zipfile.ZipInfo(directory + "/", date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = (stat.S_IFDIR | 0o700) << 16
                archive.writestr(info, b"")
            for entry in description.entries:
                info = zipfile.ZipInfo(entry.path, date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o600 << 16
                info.file_size = entry.size
                with (exported.path / entry.path).open("rb") as source:
                    with archive.open(info, "w", force_zip64=entry.size >= zipfile.ZIP64_LIMIT) as output:
                        shutil.copyfileobj(source, output, length=1024 * 1024)
        name = description.file_name
        return _PreparedDownload(temporary, archive_path,
                                 name if name.lower().endswith(".zip") else name + ".zip",
                                 "application/zip")
    except BaseException:
        temporary.cleanup()
        raise


class AssetDownloadResponse(Response):
    """Own staging until FileResponse finishes, including a disconnected send."""

    def __init__(self, *, memory, memory_ref: str, root: Path, slots: asyncio.Semaphore, entry_path: str | None = None):
        super().__init__()
        self._memory = memory
        self._memory_ref = memory_ref
        self._root = root
        self._slots = slots
        self._entry_path = entry_path

    async def __call__(self, scope, receive, send):
        try:
            await asyncio.wait_for(self._slots.acquire(), timeout=0.05)
        except TimeoutError as error:
            raise HTTPException(status_code=503, detail={"code": "asset_io_busy"}) from error
        prepared = None
        preparation = asyncio.create_task(asyncio.to_thread(
            _prepare_download, self._memory, self._memory_ref, self._root, entry_path=self._entry_path))
        try:
            # A large, healthy copy may take longer than a metadata watchdog.
            # Shield its worker so cancellation cannot lose its cleanup owner.
            prepared = await asyncio.shield(preparation)
            response = FileResponse(prepared.path, media_type=prepared.media_type,
                headers={"Content-Disposition": "attachment; filename*=UTF-8''"
                         + quote(prepared.file_name, safe="")})
            # Keep ownership through the final body chunk rather than handing
            # the temporary path to a server extension that could outlive us.
            file_scope = {**scope, "extensions": {
                key: value for key, value in scope.get("extensions", {}).items()
                if key != "http.response.pathsend"
            }}
            await response(file_scope, receive, send)
        finally:
            async def clean_up():
                try:
                    try:
                        result = await asyncio.shield(preparation)
                    except BaseException:
                        # The preparation worker removes its partial outputs.
                        return
                    await asyncio.to_thread(result.close)
                finally:
                    self._slots.release()

            # Cleanup outlives a cancelled response and remains off the event
            # loop even for a corpus with many files. Its slot is released if
            # deletion itself fails, so one storage fault cannot lock downloads.
            cleanup = asyncio.create_task(clean_up())
            _cleanup_tasks.add(cleanup)
            def finished(completed):
                _cleanup_tasks.discard(completed)
                if not completed.cancelled() and completed.exception() is not None:
                    error = completed.exception()
                    LOGGER.error("Asset download cleanup failed",
                                 exc_info=(type(error), error, error.__traceback__))
            cleanup.add_done_callback(finished)
            if preparation.done():
                await asyncio.shield(cleanup)
