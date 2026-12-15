"""One Linux provider tree, with child wait ownership confined to a helper."""

from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import signal
import select
import subprocess
import sys
import time


DEFAULT_GRACE_SECONDS = 15.0
SIGKILL_DRAIN_SECONDS = 15.0


def _effective_grace_seconds(env: object = None) -> float:
    mapping = env if isinstance(env, dict) else os.environ
    raw = mapping.get("META_RESEARCH_PROCESS_TREE_GRACE_SECONDS_TEST")
    if raw is not None:
        try:
            return max(0.2, float(raw))
        except (TypeError, ValueError):
            pass
    return DEFAULT_GRACE_SECONDS


class ProviderTreeError(RuntimeError):
    pass


def _pidfd_open(pid: int) -> int:
    if sys.platform != "linux":
        raise ProviderTreeError("provider_tree_platform_unsupported")
    pidfd_open = getattr(os, "pidfd_open", None)
    if callable(pidfd_open):
        return pidfd_open(pid, 0)
    libc = ctypes.CDLL(None, use_errno=True)
    descriptor = libc.syscall(434, pid, 0)
    if descriptor < 0:
        raise OSError(ctypes.get_errno(), "provider pidfd_open")
    return descriptor


def _signal_pidfd(descriptor: int, signum: int) -> None:
    send_sig = getattr(signal, "pidfd_send_signal", None)
    if callable(send_sig):
        send_sig(descriptor, signum)
        return
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.syscall(424, descriptor, signum, 0, 0):
        raise OSError(ctypes.get_errno(), "provider pidfd_send_signal")


class LinuxProviderJob:
    def __init__(self) -> None:
        self._process: subprocess.Popen[bytes] | None = None
        self._control: int | None = None
        self._pidfd: int | None = None
        self._result: dict[str, object] | None = None
        self._grace_seconds: float = DEFAULT_GRACE_SECONDS

    def spawn(self, argv: list[str], **options: object) -> subprocess.Popen[bytes]:
        self._grace_seconds = _effective_grace_seconds(options.get("env"))
        descriptor = _pidfd_open(os.getpid())
        try:
            _signal_pidfd(descriptor, 0)
        finally:
            os.close(descriptor)
        read_fd, write_fd = os.pipe()
        try:
            process = subprocess.Popen(
                [sys.executable, "-m", __name__, str(write_fd), *argv],
                pass_fds=(write_fd,), **options,
            )
        except BaseException:
            os.close(read_fd)
            raise
        finally:
            os.close(write_fd)
        self._process = process
        self._control = read_fd
        try:
            self._pidfd = _pidfd_open(process.pid)
        except OSError:
            process.terminate()
            process.wait(timeout=3)
            raise ProviderTreeError("provider_tree_handle_unavailable")
        if not select.select([read_fd], [], [], 5)[0] or os.read(read_fd, 1) != b"R":
            raise ProviderTreeError("provider_tree_start_unconfirmed")
        return process

    def result(self) -> dict[str, object]:
        if self._result is not None:
            return self._result
        if self._process is None or self._process.poll() is None:
            raise ProviderTreeError("provider_tree_not_terminal")
        if self._control is None:
            raise ProviderTreeError("provider_tree_proof_missing")
        raw = os.read(self._control, 4097)
        os.close(self._control)
        self._control = None
        try:
            result = json.loads(raw)
        except (ValueError, UnicodeError) as error:
            raise ProviderTreeError("provider_tree_proof_missing") from error
        if (
            self._process.returncode != 0
            or not isinstance(result, dict)
            or set(result) != {"returncode", "descendants_terminated", "launch_failed", "tree_closed", "native_started"}
            or type(result["native_started"]) is not bool
            or (type(result["returncode"]) is not int if result["native_started"] else result["returncode"] is not None)
            or type(result["descendants_terminated"]) is not bool
            or type(result["launch_failed"]) is not bool
            or result["tree_closed"] is not True
        ):
            raise ProviderTreeError("provider_tree_proof_invalid")
        self._result = result
        return result

    def active_process_count(self) -> int:
        if self._process is None:
            return 0
        if self._process.poll() is None:
            return 1
        self.result()
        return 0

    def terminate(self, exit_code: int = 1) -> bool:
        if self._process is None:
            return True
        if self._process.poll() is None:
            assert self._pidfd is not None
            try:
                _signal_pidfd(self._pidfd, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                self._process.wait(timeout=self._grace_seconds + 5.0)
            except subprocess.TimeoutExpired:
                return False
        self.result()
        return True

    def close(self) -> None:
        try:
            if self._process is not None and self._process.poll() is None:
                self.terminate()
        finally:
            for descriptor in (self._pidfd, self._control):
                if descriptor is not None:
                    os.close(descriptor)
            self._pidfd = self._control = None


def _read_proc_children_map() -> tuple[dict[int, list[int]], dict[int, int]]:
    """Build (ppid -> child_pids, pid -> pgid) maps from /proc."""
    children_map: dict[int, list[int]] = {}
    pgid_map: dict[int, int] = {}
    proc_root = Path("/proc")
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return children_map, pgid_map
    for entry in entries:
        name = entry.name
        if not name.isdigit():
            continue
        pid = int(name)
        try:
            stat_text = (entry / "stat").read_text(encoding="utf-8", errors="ignore")
            rparen = stat_text.rfind(")")
            if rparen < 0:
                continue
            fields = stat_text[rparen + 2 :].split()
            if len(fields) < 3:
                continue
            ppid = int(fields[1])
            pgid = int(fields[2])
            children_map.setdefault(ppid, []).append(pid)
            pgid_map[pid] = pgid
        except (OSError, ValueError):
            continue
    return children_map, pgid_map


def _collect_descendant_pids(root_pid: int) -> tuple[list[int], set[int]]:
    """Recursively collect all descendant PIDs and their PGIDs under /proc."""
    children_map, pgid_map = _read_proc_children_map()
    visited: set[int] = set()
    ordered: list[int] = []
    stack: list[int] = [root_pid]

    # Seed from /proc/<root>/task/*/children in addition to /proc/<pid>/stat
    task_root = Path(f"/proc/{root_pid}/task")
    try:
        for task_dir in task_root.iterdir():
            try:
                for tok in (task_dir / "children").read_text().split():
                    child_pid = int(tok)
                    if child_pid not in visited and child_pid != root_pid:
                        visited.add(child_pid)
                        ordered.append(child_pid)
                        stack.append(child_pid)
            except (OSError, ValueError):
                continue
    except OSError:
        pass

    while stack:
        current = stack.pop()
        for child_pid in children_map.get(current, ()):
            if child_pid not in visited and child_pid != root_pid:
                visited.add(child_pid)
                ordered.append(child_pid)
                stack.append(child_pid)
    helper_pgid = os.getpgid(root_pid)
    pgids = {
        pgid_map[p]
        for p in ordered
        if p in pgid_map and pgid_map[p] > 0 and pgid_map[p] != helper_pgid
    }
    return ordered, pgids


def _signal_children(
    root_pid: int, signum: int, native_pid: int | None = None
) -> None:
    descendants, pgids = _collect_descendant_pids(root_pid)
    helper_pgid = os.getpgid(root_pid)
    if native_pid is not None:
        try:
            native_pgid = os.getpgid(native_pid)
            if native_pgid > 0 and native_pgid != helper_pgid:
                pgids.add(native_pgid)
        except OSError:
            pass
    for pgid in pgids:
        try:
            os.killpg(pgid, signum)
        except ProcessLookupError:
            pass
        except PermissionError:
            pass
    for pid in descendants:
        try:
            descriptor = _pidfd_open(pid)
            try:
                _signal_pidfd(descriptor, signum)
            finally:
                os.close(descriptor)
        except (ProcessLookupError, OSError):
            try:
                os.kill(pid, signum)
            except OSError:
                pass


def _signal_tree(root_pid: int, native_pid: int | None, signum: int) -> None:
    _signal_children(root_pid, signum, native_pid)


def _run(control: int, argv: list[str]) -> None:
    stopping = False
    grace_seconds = _effective_grace_seconds()

    def stop(_signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    os.set_inheritable(control, False)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0):
        raise OSError(ctypes.get_errno(), "provider subreaper")
    descriptor = _pidfd_open(os.getpid())
    try:
        _signal_pidfd(descriptor, 0)
    finally:
        os.close(descriptor)
    os.write(control, b"R")
    native = None
    code = None
    launch_failed = False
    if not stopping:
        try:
            native = subprocess.Popen(argv, close_fds=True, start_new_session=True)
        except OSError:
            launch_failed = True
    cleanup_started = None
    descendants_terminated = False
    my_pid = os.getpid()
    while True:
        reaped_all = False
        while True:
            try:
                pid, status = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                reaped_all = True
                break
            if pid == 0:
                break
            if native is not None and pid == native.pid:
                code = os.waitstatus_to_exitcode(status)
                native.returncode = code
        if reaped_all:
            survivors, _ = _collect_descendant_pids(my_pid)
            if not survivors:
                if code is None and native is not None:
                    raise ProviderTreeError("provider_native_status_missing")
                os.write(
                    control,
                    json.dumps(
                        {
                            "returncode": code,
                            "descendants_terminated": descendants_terminated,
                            "launch_failed": launch_failed,
                            "tree_closed": True,
                            "native_started": native is not None,
                        }
                    ).encode(),
                )
                return
            stopping = True
        if stopping or code is not None:
            now = time.monotonic()
            if cleanup_started is None:
                cleanup_started = now
                descendants_terminated = code is not None and native is not None
            elapsed = now - cleanup_started
            if elapsed > grace_seconds + SIGKILL_DRAIN_SECONDS:
                os.write(
                    control,
                    json.dumps(
                        {
                            "returncode": code,
                            "descendants_terminated": False,
                            "launch_failed": launch_failed,
                            "tree_closed": False,
                            "native_started": native is not None,
                        }
                    ).encode(),
                )
                raise ProviderTreeError("provider_descendant_cleanup_failed")
            sig = signal.SIGKILL if elapsed >= grace_seconds else signal.SIGTERM
            _signal_tree(my_pid, None if native is None else native.pid, sig)
        time.sleep(0.02)


def main() -> int:
    try:
        _run(int(sys.argv[1]), sys.argv[2:])
    except (OSError, ValueError, ProviderTreeError):
        return 70
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
