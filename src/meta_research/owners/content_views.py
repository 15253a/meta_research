"""RM-owned zero-copy hardlink read views under `<data-root>/run/content-views/`.

Managed directories (<= 256 MiB and <= 20,000 files) and single binary files
(exempt from the 256 MiB directory cap) are materialized via POSIX `os.link`
(falling back to `durable=False` streaming copy + `0o400` on `EXDEV`) inside
plain `0o700` directories keyed only by short refs (zero 64-hex paths, no
`description.json`). Eviction uses non-blocking per-key `flock`, never unlinks
`lock-*`, refreshes `os.utime(lock_path, None)` on every hit, and detaches
expired entries with `os.rename` -> `shutil.rmtree` without touching leaf modes.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
import errno
import fcntl
import os
from pathlib import Path, PurePosixPath
import secrets
import shutil
import stat
import time

from meta_research.errors import ContractViolation
from meta_research.owners.common import (
    deterministic_short_ref,
    is_safe_workspace_dirname,
)

CONTENT_VIEW_MAX_BYTES = 256 * 1024 * 1024
CONTENT_VIEW_MAX_FILES = 20_000
CONTENT_VIEW_CACHE_MAX_BYTES = 4 * 1024 * 1024 * 1024
CONTENT_VIEW_GRACE_SECONDS = 30 * 60
_COPY_CHUNK_BYTES = 1024 * 1024


def default_content_views_root(object_store: Path) -> Path:
    resolved = Path(object_store)
    if resolved.name == "sha256" and resolved.parent.name == "objects":
        return resolved.parent.parent / "run" / "content-views"
    return resolved.parent / "run" / "content-views"


def _subtree_suffix(kind: str, entry_path: str) -> str:
    return deterministic_short_ref("sub", {"kind": kind, "entry_path": entry_path}).split("_", 1)[1]


def _require_safe_view_key(key: str) -> None:
    if not is_safe_workspace_dirname(key):
        raise ContractViolation(
            "input.invalid",
            path="content_view_key",
            message="Content view key is invalid.",
            legacy_code="content_view_key_invalid",
        )


def view_key_for_directory(base_short_ref: str, entry_path: str | None) -> str:
    _require_safe_view_key(base_short_ref)
    if entry_path is None:
        return base_short_ref
    return f"{base_short_ref}__{_subtree_suffix('directory', entry_path)}"


def view_key_for_file(base_short_ref: str, entry_path: str | None) -> str:
    _require_safe_view_key(base_short_ref)
    if entry_path is None:
        return base_short_ref
    return f"{base_short_ref}__{_subtree_suffix('file', entry_path)}"


def _link_or_copy_readonly(source: Path, destination: Path, *, allow_hardlink: bool = True) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if allow_hardlink:
        try:
            os.link(source, destination)
            return
        except OSError as error:
            if error.errno != errno.EXDEV:
                raise
    # Cross-device fallback (or non-managed fallback): durable=False streaming copy + 0o400.
    with source.open("rb") as src, destination.open("wb") as dst:
        while chunk := src.read(_COPY_CHUNK_BYTES):
            dst.write(chunk)
    destination.chmod(0o400)


def _dir_logical_bytes(path: Path) -> int:
    total = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        stack.append(Path(entry.path))
                    elif stat.S_ISREG(info.st_mode):
                        total += info.st_size
        except OSError:
            continue
    return total


def _read_lock_weight(lock_path: Path, view_path: Path) -> int:
    try:
        raw = lock_path.read_text(encoding="utf-8").strip()
        if raw:
            weight = int(raw)
            if weight >= 0:
                return weight
    except (OSError, ValueError):
        pass
    return _dir_logical_bytes(view_path)


def _write_lock_weight(fd: int, weight: int) -> None:
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        os.ftruncate(fd, 0)
        os.write(fd, f"{weight}\n".encode("ascii"))
    except OSError:
        pass


class ContentViewCache:
    """Short-ref `0o700` read-only view cache backed by RM `0o400` hardlinks."""

    def __init__(
        self,
        root: Path,
        *,
        max_bytes: int = CONTENT_VIEW_CACHE_MAX_BYTES,
        grace_seconds: float = CONTENT_VIEW_GRACE_SECONDS,
    ) -> None:
        self._root = Path(root)
        self._max_bytes = max_bytes
        self._grace_seconds = grace_seconds

    @property
    def root(self) -> Path:
        return self._root

    def _open_lock(self, view_key: str) -> tuple[int, Path]:
        self._root.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock_path = self._root / f"lock-{view_key}"
        fd = os.open(
            lock_path,
            os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        return fd, lock_path

    def materialize_directory(
        self,
        *,
        view_key: str,
        files: Iterable[tuple[str, Path, bool]],
        directories: Sequence[str],
        subtree_bytes: int,
    ) -> Path:
        _require_safe_view_key(view_key)
        created = False
        fd, lock_path = self._open_lock(view_key)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            target = self._root / view_key
            if target.is_dir() and not target.is_symlink():
                os.utime(lock_path, None)
                return target
            staging = self._root / f".staging-{view_key}"
            if staging.exists() or staging.is_symlink():
                shutil.rmtree(staging, ignore_errors=True)
            staging.mkdir(mode=0o700)
            try:
                for rel_dir in directories:
                    (staging / rel_dir).mkdir(parents=True, exist_ok=True, mode=0o700)
                for rel_path, source_path, allow_hardlink in files:
                    _link_or_copy_readonly(
                        source_path,
                        staging / rel_path,
                        allow_hardlink=allow_hardlink,
                    )
                os.rename(staging, target)
                _write_lock_weight(fd, subtree_bytes)
                os.utime(lock_path, None)
                created = True
            finally:
                if staging.exists():
                    shutil.rmtree(staging, ignore_errors=True)
        finally:
            os.close(fd)
        if created:
            self.evict()
        return target

    def materialize_binary_file(
        self,
        *,
        view_key: str,
        filename: str,
        source: Path,
        file_size: int,
        allow_hardlink: bool = True,
    ) -> Path:
        _require_safe_view_key(view_key)
        safe_name = PurePosixPath(filename).name
        if not safe_name or safe_name in {".", ".."} or "/" in safe_name or "\\" in safe_name:
            safe_name = "content.bin"
        created = False
        fd, lock_path = self._open_lock(view_key)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            target_dir = self._root / view_key
            target_file = target_dir / safe_name
            if target_dir.is_dir() and not target_dir.is_symlink() and target_file.is_file():
                os.utime(lock_path, None)
                return target_file
            staging = self._root / f".staging-{view_key}"
            if staging.exists() or staging.is_symlink():
                shutil.rmtree(staging, ignore_errors=True)
            staging.mkdir(mode=0o700)
            try:
                _link_or_copy_readonly(source, staging / safe_name, allow_hardlink=allow_hardlink)
                if target_dir.exists() and not target_dir.is_symlink():
                    evicting = self._root / f".evicting-{view_key}-{secrets.token_hex(4)}"
                    os.rename(target_dir, evicting)
                    shutil.rmtree(evicting, ignore_errors=True)
                os.rename(staging, target_dir)
                _write_lock_weight(fd, file_size)
                os.utime(lock_path, None)
                created = True
            finally:
                if staging.exists():
                    shutil.rmtree(staging, ignore_errors=True)
        finally:
            os.close(fd)
        if created:
            self.evict()
        return target_dir / safe_name

    def evict(
        self,
        *,
        max_bytes: int | None = None,
        grace_seconds: float | None = None,
    ) -> tuple[str, ...]:
        """Evict expired views oldest-first under non-blocking per-key flock.

        Never unlinks `lock-*`; detaches via atomic `os.rename` into `.evicting-*`
        then calls plain `shutil.rmtree` on `0o700` dirs (decrementing `st_nlink`
        without touching RM leaf `0o400` inode permissions).
        """
        if not self._root.is_dir() or self._root.is_symlink():
            return ()
        budget = self._max_bytes if max_bytes is None else max_bytes
        grace = self._grace_seconds if grace_seconds is None else grace_seconds
        candidates: list[tuple[float, int, Path]] = []
        total_bytes = 0
        try:
            entries = list(os.scandir(self._root))
        except OSError:
            return ()
        for entry in entries:
            name = entry.name
            if name.startswith(".") or name.startswith("lock-"):
                continue
            try:
                if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                    continue
                view_path = Path(entry.path)
                lock_path = self._root / f"lock-{name}"
                try:
                    mtime = lock_path.stat().st_mtime
                except OSError:
                    mtime = entry.stat(follow_symlinks=False).st_mtime
                weight = _read_lock_weight(lock_path, view_path)
            except OSError:
                continue
            total_bytes += weight
            candidates.append((mtime, weight, view_path))
        if total_bytes <= budget:
            return ()
        candidates.sort(key=lambda item: (item[0], item[2].name))
        evicted: list[str] = []
        for _mtime, weight, view_path in candidates:
            if total_bytes <= budget:
                break
            key = view_path.name
            lock_path = self._root / f"lock-{key}"
            try:
                fd = os.open(
                    lock_path,
                    os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0),
                    0o600,
                )
            except OSError:
                continue
            evicting: Path | None = None
            try:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                except OSError as error:
                    if error.errno in {errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK}:
                        continue
                    raise
                try:
                    fresh_mtime = os.fstat(fd).st_mtime
                except OSError:
                    continue
                if time.time() - fresh_mtime < grace:
                    continue
                if not view_path.exists() or view_path.is_symlink():
                    continue
                target_evicting = self._root / f".evicting-{key}-{secrets.token_hex(4)}"
                try:
                    os.rename(view_path, target_evicting)
                except OSError:
                    continue
                evicting = target_evicting
            finally:
                os.close(fd)
            if evicting is not None:
                shutil.rmtree(evicting, ignore_errors=True)
                total_bytes -= weight
                evicted.append(key)
        return tuple(evicted)
