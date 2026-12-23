"""Public, frozen Target input contract and bounded 3-way JSON result semantics."""
from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import dataclass
import json
import os
from pathlib import Path
import stat
import sys

from meta_research.baseline_identity import normalize_baseline_declaration
from meta_research.bundle_protocol import (
    BUNDLE_PROJECTION_MAX_TUPLE_ITEMS,
    TARGET_METRIC_MAX_DEPTH,
    TargetMetricValue,
    valid_target_metric_value,
    _target_metric_shape,
)
from meta_research.bundle_target_contract import measurement_contract_to_dict
from meta_research.errors import (
    ValidationIssue,
    ValidationIssueCollector,
)
from meta_research.owners.common import OwnerConflict, canonical_json
from meta_research.target_implementation_bundle import (
    TargetImplementationBundleError, validate_bundle_relative_path,
)

IMPLEMENTATION_IGNORE_COMPONENTS = frozenset({
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    "node_modules",
})

_RETAINED_PRODUCT_DIRS = (
    ("outputs/analysis", "analysis"),
    ("outputs/data", "data"),
    ("outputs/environments", "environment"),
    ("outputs/literature", "literature"),
    ("outputs/checkpoints", "checkpoint"),
)
_ATTRIBUTED_PRODUCT_ROLES = frozenset({"analysis", "data", "environment", "literature", "checkpoint"})

TARGET_NOTE_ARTIFACT_PATHS = frozenset({
    "outputs/analysis/research-note.md",
    "handoff/final-message.md",
})
RETAINED_ARTIFACT_ROLES = frozenset({"log", "analysis", "data", "checkpoint", "environment", "literature"})
ASSESSMENT_QUALIFYING_ROLES = frozenset({"analysis", "data", "environment", "literature", "log"})
LITERATURE_FULLTEXT_STATUSES = frozenset({"obtained", "abstract_only", "missing"})

_NORMAL_TOP_KEYS = frozenset({"baseline", "runs", "retained_artifacts", "candidates", "notes"})
_BARRIER_KINDS = ("semantic_barrier", "technical_blocker")
_BARRIER_INNER_KEYS = frozenset({
    "reason", "attempted_work", "evidence_refs", "artifact_paths", "required_changes",
})
_RETIRED_TOP_KEYS = frozenset({
    "formal_runs",
    "metrics",
    "result_disposition",
    "schema_ref",
    "dataset_candidates",
    "environment_candidates",
    "literature_candidates",
    "baseline_forward_contract",
    "variant_recipe",
    "origin",
})
_RETIRED_RUN_KEYS = frozenset({
    "implementation_revision_ref",
    "checkpoint_role_refs",
    "checkpoint_version_refs",
    "baseline_forward_contract",
    "variant_recipe",
    "origin",
})
_RETIRED_EVAL_KEYS = frozenset({
    "evaluation_ref",
    "metric_result_ref",
    "attempt_key",
    "checkpoint_role_refs",
    "checkpoint_version_refs",
    "origin",
})
_ALLOWED_RUN_KEYS = frozenset({
    "run_key", "label", "status", "summary", "baseline", "variant",
    "implementation_paths", "artifact_paths", "checkpoint_paths",
    "input_refs", "local_inputs", "variant_ref", "variant_run_ref",
    "evaluations",
})
_ALLOWED_EVAL_KEYS = frozenset({
    "status", "summary", "verdict", "metrics",
    "artifact_paths", "checkpoint_paths", "evaluation_attempt_ref",
})
_ALLOWED_CANDIDATE_GROUPS = frozenset({"datasets", "environments", "literature"})
_CANDIDATE_DS_ENV_ALLOWED_KEYS = {
    "datasets": frozenset({"path", "summary", "source_dataset_refs", "semantic_key", "processing"}),
    "environments": frozenset({"path", "summary", "source_environment_refs", "semantic_key", "processing"}),
}
_CANDIDATE_SOURCE_REFS_SPEC = {
    "datasets": ("source_dataset_refs", "dataset_"),
    "environments": ("source_environment_refs", "environment_"),
}
_CANDIDATE_LITERATURE_ALLOWED_KEYS = frozenset({
    "path", "summary", "paper_id", "fulltext_status", "title", "source", "record_ref",
})
_MAX_SOURCE_REFS = 64
_MAX_RUNS = 100
_CONVENTIONAL_FREEZE_OPTIONAL_DIRS = (
    "outputs/data",
    "outputs/checkpoints",
    "outputs/analysis",
    "outputs/environments",
    "outputs/literature",
    "logs",
)
_LOCAL_INPUT_ALLOWED_ROLES = frozenset({"checkpoint", "analysis", "data", "environment", "literature", "log"})


@dataclass(frozen=True, slots=True)
class ResultDraftValidation:
    issues: tuple[ValidationIssue, ...]
    work: tuple[tuple[dict[str, object], dict[str, object] | None], ...]
    is_semantic_barrier: bool
    encoded: bytes | None
    is_technical_blocker: bool = False
    barrier_kind: str | None = None
    normalized_metrics: dict[str, TargetMetricValue] = None  # type: ignore[assignment]
    metric_failures: tuple[dict[str, object], ...] = ()
    external_protocol_evaluations: tuple[dict[str, object], ...] = ()
    run_only: bool = False
    primary_run_key: str | None = None
    primary_attempt_key: str | None = None
    ignored_implementation_count: int = 0
    implementation_effective: str | None = None

    def __post_init__(self) -> None:
        if self.normalized_metrics is None:
            object.__setattr__(self, "normalized_metrics", {})


def _path_hits_implementation_ignore(rel_path: str) -> str | None:
    """Return the first ignored path component if rel_path is under implementation/ and hits the 8-item ignore set."""
    if rel_path == "implementation" or not rel_path.startswith("implementation/"):
        return None
    for part in rel_path.split("/")[1:]:
        if part in IMPLEMENTATION_IGNORE_COMPONENTS:
            return part
    return None


def qualifying_assessment_summary(value: object) -> bool:
    return isinstance(value, str) and 1 <= len(value.strip()) <= 4000


def qualifying_assessment_verdict(value: object) -> bool:
    return isinstance(value, str) and 1 <= len(value.strip()) <= 128


def is_target_note_entry(entry: dict[str, object]) -> bool:
    """Only a canonical note file or a proven note-only snapshot is Target content."""
    metadata = entry.get("research_note")
    if entry.get("role") != "analysis" or not isinstance(metadata, dict) or not metadata:
        return False
    if entry.get("artifact_kind") == "file":
        return entry.get("declared_relative_path") in TARGET_NOTE_ARTIFACT_PATHS
    return (
        entry.get("artifact_kind") == "directory"
        and entry.get("declared_relative_path") == "outputs/analysis"
        and metadata.get("note_only") is True
    )


def qualifying_manifest_artifact_bytes(entry: dict[str, object]) -> int | None:
    if entry.get("role") not in ASSESSMENT_QUALIFYING_ROLES or is_target_note_entry(entry):
        return None
    byte_count = entry.get("byte_count")
    metadata = entry.get("research_note")
    if (
        entry.get("artifact_kind") == "directory"
        and entry.get("declared_relative_path") == "outputs/analysis"
        and isinstance(metadata, dict)
        and "other_content_bytes" in metadata
    ):
        byte_count = metadata["other_content_bytes"]
    return byte_count if type(byte_count) is int and byte_count > 0 else None


def _effective_workspace_role(relative_path: str, role_overrides: dict[str, str]) -> str | None:
    if relative_path in role_overrides:
        return role_overrides[relative_path]
    parts = relative_path.split("/")
    for end in range(len(parts) - 1, 0, -1):
        parent = "/".join(parts[:end])
        if parent in role_overrides:
            return role_overrides[parent]
    return _workspace_artifact_role(relative_path, role_overrides)


def _declared_path_effective_role(relative_path: str, role_overrides: dict[str, str]) -> str | None:
    """Resolve effective role for an explicitly declared path matching freezer precedence."""
    direct = _workspace_artifact_role(relative_path, role_overrides)
    if direct is not None:
        return direct
    parts = relative_path.split("/")
    for end in range(len(parts) - 1, 0, -1):
        parent = "/".join(parts[:end])
        if parent in role_overrides:
            return role_overrides[parent]
    return None


def _preflight_run_uses_single_key_eval_reuse(run: object) -> bool:
    if not isinstance(run, dict):
        return False
    evaluations = run.get("evaluations")
    if not isinstance(evaluations, list):
        return False
    for attempt in evaluations:
        if not isinstance(attempt, dict):
            continue
        attempt_status = attempt.get("status", "executed")
        if (
            isinstance(attempt_status, str)
            and attempt_status not in {"blocked", "cancelled", "not_executed"}
            and bool(attempt.get("evaluation_attempt_ref"))
        ):
            return True
    return False


def _collapse_physical_roots(paths: set[str]) -> set[str]:
    return {
        path for path in paths
        if not any(path.startswith(ancestor + "/") for ancestor in paths if ancestor != path)
    }


def _preflight_role_overrides(document: dict[str, object]) -> dict[str, str]:
    retained_raw = document.get("retained_artifacts", [])
    overrides: dict[str, str] = {}
    if isinstance(retained_raw, list):
        for item in retained_raw:
            if not isinstance(item, dict):
                continue
            rel = item.get("path")
            role = item.get("role")
            if isinstance(rel, str) and isinstance(role, str) and role in RETAINED_ARTIFACT_ROLES:
                try:
                    overrides[validate_bundle_relative_path(rel)] = role
                except TargetImplementationBundleError:
                    continue
    return overrides


def _valid_implementation_paths_list(paths: object) -> list[str] | None:
    """Accept [] or distinct canonical paths equal to 'implementation' or under 'implementation/'."""
    if not isinstance(paths, list):
        return None
    canonical: list[str] = []
    for path in paths:
        if not isinstance(path, str):
            return None
        try:
            norm = validate_bundle_relative_path(path)
        except TargetImplementationBundleError:
            return None
        if norm != path or (norm != "implementation" and not norm.startswith("implementation/")):
            return None
        canonical.append(norm)
    if len(set(canonical)) != len(canonical):
        return None
    return canonical


def _workspace_artifact_role(relative_path: str, role_overrides: dict[str, str]) -> str | None:
    if relative_path in role_overrides:
        return role_overrides[relative_path]
    for prefix, role in (
        ("outputs/analysis", "analysis"),
        ("outputs/data", "data"),
        ("outputs/environments", "environment"),
        ("outputs/literature", "literature"),
        ("logs", "log"),
        ("outputs/checkpoints", "checkpoint"),
    ):
        if relative_path == prefix or relative_path.startswith(prefix + "/"):
            return role
    return None


def _workspace_path_qualifying_assessment_artifact(
    workspace_root: Path,
    relative_path: object,
    *,
    role_overrides: dict[str, str],
) -> bool:
    if not isinstance(relative_path, str):
        return False
    try:
        canonical = validate_bundle_relative_path(relative_path)
    except TargetImplementationBundleError:
        return False
    if canonical in TARGET_NOTE_ARTIFACT_PATHS:
        return False
    if _workspace_artifact_role(canonical, role_overrides) not in ASSESSMENT_QUALIFYING_ROLES:
        return False
    target = workspace_root / canonical
    try:
        if target.is_symlink() or not target.exists():
            return False
        if target.is_file():
            return target.stat().st_size > 0
        if target.is_dir():
            for child in target.rglob("*"):
                if child.is_symlink() or not child.is_file():
                    continue
                child_rel = child.relative_to(workspace_root).as_posix()
                if child_rel not in TARGET_NOTE_ARTIFACT_PATHS and child.stat().st_size > 0:
                    return True
    except OSError:
        return False
    return False


def _scan_freeze_scope_symlinks(
    workspace_root: Path,
    document: dict[str, object],
    *,
    is_barrier: bool,
    barrier_kind: str | None = None,
) -> tuple[list[ValidationIssue], int, str | None]:
    """Scan completion freeze scope without following symlinks.

    Skips IMPLEMENTATION_IGNORE_COMPONENTS at any depth under implementation/
    (without skipping .gitignore). Returns (issues, ignored_impl_count, implementation_effective).
    """
    issues: list[ValidationIssue] = []
    seen_symlinks: set[str] = set()
    seen_non_dir_ancestors: set[tuple[str, str]] = set()
    scanned_dirs: set[str] = set()
    ignored_impl_count = 0
    has_non_ignored_impl_entry = False

    def record_symlink_target(rel_path: str) -> None:
        if rel_path in seen_symlinks:
            return
        seen_symlinks.add(rel_path)
        issues.append(ValidationIssue(
            code="input.invalid",
            path=rel_path,
            expected="regular file or directory (no symlinks)",
            message=f"Symlink {rel_path!r} is forbidden inside the completion freeze scope; replace with a regular file or directory, or remove it.",
        ))

    def record_non_dir_ancestor(rel_path: str, prefix: str, field: str) -> None:
        key = (rel_path, prefix)
        if key in seen_non_dir_ancestors:
            return
        seen_non_dir_ancestors.add(key)
        issues.append(ValidationIssue(
            code="input.invalid",
            path=field,
            expected="directory ancestor",
            message=f"Declared path {rel_path!r} cannot be traversed because ancestor {prefix!r} is not a directory.",
        ))

    retained_paths: list[tuple[str, str]] = []
    retained_raw = document.get("retained_artifacts", [])
    if isinstance(retained_raw, list):
        for idx, item in enumerate(retained_raw):
            if isinstance(item, dict) and isinstance(item.get("path"), str):
                try:
                    retained_paths.append((
                        validate_bundle_relative_path(item["path"]),
                        f"retained_artifacts[{idx}].path",
                    ))
                except TargetImplementationBundleError:
                    continue

    barrier_artifact_paths: list[tuple[str, str]] = []
    if is_barrier and barrier_kind and isinstance(document.get(barrier_kind), dict):
        raw_ap = document[barrier_kind].get("artifact_paths")  # type: ignore[union-attr]
        if isinstance(raw_ap, list):
            for idx, rel in enumerate(raw_ap):
                if isinstance(rel, str):
                    try:
                        norm = validate_bundle_relative_path(rel)
                    except TargetImplementationBundleError:
                        continue
                    if _path_hits_implementation_ignore(norm) is None:
                        barrier_artifact_paths.append((norm, f"{barrier_kind}.artifact_paths[{idx}]"))

    selected_impl_paths: list[tuple[str, str]] = []
    has_empty_impl_declaration = False
    has_omitted_impl_non_reused = False
    if not is_barrier:
        runs = document.get("runs")
        if isinstance(runs, list):
            for idx, run in enumerate(runs):
                if not isinstance(run, dict):
                    continue
                status = run.get("status", "executed")
                if (
                    not isinstance(status, str)
                    or status not in {"executed", "failed"}
                    or run.get("variant_run_ref")
                    or _preflight_run_uses_single_key_eval_reuse(run)
                ):
                    continue
                if "implementation_paths" not in run or run.get("implementation_paths") is None:
                    has_omitted_impl_non_reused = True
                    continue
                valid_paths = _valid_implementation_paths_list(run.get("implementation_paths"))
                if valid_paths is None:
                    continue
                if not valid_paths:
                    has_empty_impl_declaration = True
                    continue
                for p in valid_paths:
                    if _path_hits_implementation_ignore(p) is None:
                        selected_impl_paths.append((p, f"runs[{idx}].implementation_paths"))

    def is_impl_scope(rel_path: str) -> bool:
        return rel_path == "implementation" or rel_path.startswith("implementation/")

    def run_scans(scan_fn) -> None:
        if is_barrier:
            scan_fn("implementation", require_exists=False, is_impl=True)
            for rel, field in retained_paths:
                scan_fn(rel, require_exists=False, missing_field=field, report_non_dir_ancestor=True)
            for rel, field in barrier_artifact_paths:
                scan_fn(rel, require_exists=True, missing_field=field, report_non_dir_ancestor=True, is_impl=is_impl_scope(rel))
            return

        if selected_impl_paths:
            seen_impl: set[str] = set()
            for p, field in sorted(selected_impl_paths, key=lambda pair: pair[0]):
                if p in seen_impl:
                    continue
                seen_impl.add(p)
                scan_fn(
                    p,
                    require_exists=True,
                    require_dir=(p == "implementation" and has_omitted_impl_non_reused),
                    missing_field=field,
                    report_non_dir_ancestor=True,
                    is_impl=True,
                )
        elif has_omitted_impl_non_reused and not has_empty_impl_declaration:
            # Empty or absent implementation/ is allowed on normal committed Targets (no-implementation).
            scan_fn("implementation", require_exists=False, require_dir=False, missing_field="runs", is_impl=True)
        else:
            scan_fn("implementation", require_exists=False, is_impl=True)

        for rel_dir in _CONVENTIONAL_FREEZE_OPTIONAL_DIRS:
            scan_fn(rel_dir, require_exists=False)

        for rel, field in retained_paths:
            scan_fn(rel, require_exists=False, missing_field=field, report_non_dir_ancestor=True)

    use_posix_dir_fd = (
        os.name == "posix"
        and hasattr(os, "O_NOFOLLOW")
        and hasattr(os, "O_DIRECTORY")
        and os.scandir in os.supports_fd
        and os.open in os.supports_dir_fd
        and os.lstat in os.supports_dir_fd
        and os.readlink in os.supports_dir_fd
    )

    if use_posix_dir_fd:
        root_flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0)
        comp_dir_flags = root_flags | os.O_NOFOLLOW
        try:
            root_fd = os.open(str(workspace_root), root_flags)
        except OSError:
            return issues, ignored_impl_count, None

        def walk_dir_fd(initial_fd: int, initial_rel: str, *, is_impl: bool) -> None:
            nonlocal ignored_impl_count, has_non_ignored_impl_entry
            stack: list[tuple[int, str, list[str], int]] = []
            pushed = False
            try:
                scanned_dirs.add(initial_rel)
                try:
                    with os.scandir(initial_fd) as it:
                        names = sorted(entry.name for entry in it)
                except OSError:
                    return
                stack.append((initial_fd, initial_rel, names, 0))
                pushed = True
                while stack:
                    dir_fd, dir_rel, child_names, child_idx = stack[-1]
                    if child_idx >= len(child_names):
                        stack.pop()
                        os.close(dir_fd)
                        continue
                    stack[-1] = (dir_fd, dir_rel, child_names, child_idx + 1)
                    name = child_names[child_idx]
                    if is_impl and name in IMPLEMENTATION_IGNORE_COMPONENTS:
                        ignored_impl_count += 1
                        continue
                    child_rel = f"{dir_rel}/{name}"
                    try:
                        child_st = os.lstat(name, dir_fd=dir_fd)
                    except OSError:
                        continue
                    if stat.S_ISLNK(child_st.st_mode):
                        if is_impl:
                            has_non_ignored_impl_entry = True
                        record_symlink_target(child_rel)
                    elif stat.S_ISDIR(child_st.st_mode):
                        if child_rel in scanned_dirs:
                            continue
                        try:
                            child_fd = os.open(name, comp_dir_flags, dir_fd=dir_fd)
                        except OSError:
                            try:
                                retry_st = os.lstat(name, dir_fd=dir_fd)
                            except OSError:
                                continue
                            if stat.S_ISLNK(retry_st.st_mode):
                                if is_impl:
                                    has_non_ignored_impl_entry = True
                                record_symlink_target(child_rel)
                            continue
                        try:
                            scanned_dirs.add(child_rel)
                            with os.scandir(child_fd) as it:
                                sub_names = sorted(entry.name for entry in it)
                        except OSError:
                            os.close(child_fd)
                            continue
                        except BaseException:
                            os.close(child_fd)
                            raise
                        stack.append((child_fd, child_rel, sub_names, 0))
                    elif is_impl:
                        has_non_ignored_impl_entry = True
            finally:
                if not pushed:
                    try:
                        os.close(initial_fd)
                    except OSError:
                        pass
                while stack:
                    fd, _, _, _ = stack.pop()
                    try:
                        os.close(fd)
                    except OSError:
                        pass

        def scan_path_posix(
            rel_path: str,
            *,
            require_exists: bool = False,
            require_dir: bool = False,
            missing_field: str = "artifacts",
            report_non_dir_ancestor: bool = False,
            is_impl: bool = False,
        ) -> None:
            nonlocal has_non_ignored_impl_entry
            parts = rel_path.split("/")
            cur_fd = root_fd
            close_cur = False
            try:
                for idx, part in enumerate(parts[:-1]):
                    prefix = "/".join(parts[:idx + 1])
                    try:
                        next_fd = os.open(part, comp_dir_flags, dir_fd=cur_fd)
                    except FileNotFoundError:
                        if require_exists:
                            issues.append(ValidationIssue(
                                code="input.invalid",
                                path=missing_field,
                                expected="existing workspace path",
                                message=f"Declared path {rel_path!r} does not exist in workspace (missing {prefix!r}).",
                            ))
                        return
                    except OSError:
                        try:
                            st = os.lstat(part, dir_fd=cur_fd)
                        except FileNotFoundError:
                            if require_exists:
                                issues.append(ValidationIssue(
                                    code="input.invalid",
                                    path=missing_field,
                                    expected="existing workspace path",
                                    message=f"Declared path {rel_path!r} does not exist in workspace (missing {prefix!r}).",
                                ))
                            return
                        except OSError:
                            return
                        if stat.S_ISLNK(st.st_mode):
                            record_symlink_target(prefix)
                        elif not stat.S_ISDIR(st.st_mode) and report_non_dir_ancestor:
                            record_non_dir_ancestor(rel_path, prefix, missing_field)
                        return
                    if close_cur:
                        os.close(cur_fd)
                    cur_fd = next_fd
                    close_cur = True

                leaf = parts[-1]
                try:
                    leaf_st = os.lstat(leaf, dir_fd=cur_fd)
                except FileNotFoundError:
                    if require_exists:
                        issues.append(ValidationIssue(
                            code="input.invalid",
                            path=missing_field,
                            expected="existing workspace path",
                            message=f"Declared path {rel_path!r} does not exist in workspace.",
                        ))
                    return
                except OSError:
                    return
                if stat.S_ISLNK(leaf_st.st_mode):
                    if is_impl:
                        has_non_ignored_impl_entry = True
                    record_symlink_target(rel_path)
                    return
                if not stat.S_ISDIR(leaf_st.st_mode):
                    if is_impl:
                        has_non_ignored_impl_entry = True
                    if require_dir:
                        issues.append(ValidationIssue(
                            code="input.invalid",
                            path=missing_field,
                            expected="directory",
                            message=f"Default implementation path {rel_path!r} must be a directory.",
                        ))
                    return
                if rel_path in scanned_dirs:
                    return
                try:
                    leaf_fd = os.open(leaf, comp_dir_flags, dir_fd=cur_fd)
                except FileNotFoundError:
                    if require_exists:
                        issues.append(ValidationIssue(
                            code="input.invalid",
                            path=missing_field,
                            expected="existing workspace path",
                            message=f"Declared path {rel_path!r} does not exist in workspace.",
                        ))
                    return
                except OSError:
                    try:
                        retry_st = os.lstat(leaf, dir_fd=cur_fd)
                    except OSError:
                        return
                    if stat.S_ISLNK(retry_st.st_mode):
                        if is_impl:
                            has_non_ignored_impl_entry = True
                        record_symlink_target(rel_path)
                    elif require_dir and not stat.S_ISDIR(retry_st.st_mode):
                        issues.append(ValidationIssue(
                            code="input.invalid",
                            path=missing_field,
                            expected="directory",
                            message=f"Default implementation path {rel_path!r} must be a directory.",
                        ))
                    return
                try:
                    if close_cur:
                        os.close(cur_fd)
                        close_cur = False
                except Exception:
                    os.close(leaf_fd)
                    raise
                walk_dir_fd(leaf_fd, rel_path, is_impl=is_impl)
            finally:
                if close_cur:
                    os.close(cur_fd)

        try:
            run_scans(scan_path_posix)
        finally:
            os.close(root_fd)
    else:
        def scan_path_fallback(
            rel_path: str,
            *,
            require_exists: bool = False,
            require_dir: bool = False,
            missing_field: str = "artifacts",
            report_non_dir_ancestor: bool = False,
            is_impl: bool = False,
        ) -> None:
            nonlocal ignored_impl_count, has_non_ignored_impl_entry
            parts = rel_path.split("/")
            cur = workspace_root
            last_stat: os.stat_result | None = None
            for idx, part in enumerate(parts):
                cur = cur / part
                prefix = "/".join(parts[:idx + 1])
                try:
                    st = os.lstat(cur)
                except FileNotFoundError:
                    if require_exists:
                        issues.append(ValidationIssue(
                            code="input.invalid",
                            path=missing_field,
                            expected="existing workspace path",
                            message=f"Declared path {rel_path!r} does not exist in workspace (missing {prefix!r}).",
                        ))
                    return
                except NotADirectoryError:
                    if report_non_dir_ancestor:
                        ancestor = "/".join(parts[:idx]) if idx > 0 else prefix
                        record_non_dir_ancestor(rel_path, ancestor, missing_field)
                    return
                except OSError:
                    return
                if stat.S_ISLNK(st.st_mode):
                    if is_impl:
                        has_non_ignored_impl_entry = True
                    record_symlink_target(prefix)
                    return
                if idx < len(parts) - 1 and not stat.S_ISDIR(st.st_mode):
                    if report_non_dir_ancestor:
                        record_non_dir_ancestor(rel_path, prefix, missing_field)
                    return
                last_stat = st
            if last_stat is None or not stat.S_ISDIR(last_stat.st_mode):
                if is_impl:
                    has_non_ignored_impl_entry = True
                if require_dir:
                    issues.append(ValidationIssue(
                        code="input.invalid",
                        path=missing_field,
                        expected="directory",
                        message=f"Default implementation path {rel_path!r} must be a directory.",
                    ))
                return
            if rel_path in scanned_dirs:
                return
            stack: list[tuple[Path, str]] = [(cur, rel_path)]
            while stack:
                dir_fs, dir_rel = stack.pop()
                if dir_rel in scanned_dirs:
                    continue
                scanned_dirs.add(dir_rel)
                try:
                    with os.scandir(dir_fs) as it:
                        entries = sorted(it, key=lambda item: item.name)
                        for entry in entries:
                            if is_impl and entry.name in IMPLEMENTATION_IGNORE_COMPONENTS:
                                ignored_impl_count += 1
                                continue
                            child_rel = f"{dir_rel}/{entry.name}"
                            try:
                                if entry.is_symlink():
                                    if is_impl:
                                        has_non_ignored_impl_entry = True
                                    record_symlink_target(child_rel)
                                elif entry.is_dir(follow_symlinks=False):
                                    stack.append((Path(entry.path), child_rel))
                                elif is_impl:
                                    has_non_ignored_impl_entry = True
                            except OSError:
                                continue
                except OSError:
                    continue

        run_scans(scan_path_fallback)

    implementation_effective: str | None = None
    if not is_barrier:
        if has_empty_impl_declaration and not selected_impl_paths:
            implementation_effective = "no-implementation"
        elif not has_non_ignored_impl_entry and not selected_impl_paths:
            implementation_effective = "no-implementation"
        else:
            implementation_effective = "present"
    return issues, ignored_impl_count, implementation_effective


def _validate_baseline_preflight(raw: object, field_path: str) -> list[ValidationIssue]:
    if raw is None:
        return []
    try:
        normalize_baseline_declaration(raw, field_path=field_path)
    except OwnerConflict as error:
        details = error.details or {}
        err_path = str(details.get("path") or field_path)
        return [ValidationIssue(
            code="input.invalid",
            path=err_path,
            expected="baseline_ref string, {baseline_ref}, {key, version='v1', description?}, or null",
            message=f"Invalid baseline declaration ({error.code}).",
        )]
    return []


def _check_preflight_runs_and_baseline(
    document: dict[str, object],
    *,
    workspace_root: Path | None,
) -> list[ValidationIssue]:
    """Preflight checks for runs[], baseline, implementation_paths, local_inputs, and checkpoint roles."""
    issues: list[ValidationIssue] = []
    if "baseline" in document and document["baseline"] is not None:
        issues.extend(_validate_baseline_preflight(document["baseline"], "baseline"))

    runs = document.get("runs")
    if not isinstance(runs, list):
        return issues

    role_overrides = _preflight_role_overrides(document)
    active_by_key: dict[str, tuple[int, dict[str, object]]] = {}
    seen_run_keys: set[str] = set()
    for idx, run in enumerate(runs):
        if not isinstance(run, dict):
            continue
        run_status = run.get("status", "executed")
        if (
            isinstance(run_status, str)
            and run_status not in {"blocked", "cancelled", "not_executed"}
            and isinstance(run.get("run_key"), str)
            and run["run_key"]
        ):
            active_by_key[run["run_key"]] = (idx, run)

    selected_impl_paths: set[str] = set()
    omitted_impl_runs: list[tuple[int, str]] = []

    for idx, run in enumerate(runs):
        run_path = f"runs[{idx}]"
        if not isinstance(run, dict):
            issues.append(ValidationIssue(
                code="input.invalid",
                path=run_path,
                expected="JSON object",
                message="Each entry in runs must be a JSON object.",
            ))
            continue

        for retired in sorted(set(run) & _RETIRED_RUN_KEYS):
            issues.append(ValidationIssue(
                code="input.invalid",
                path=f"{run_path}.{retired}",
                expected="omitted",
                message=f"Field {retired!r} is retired or forbidden on runs entries.",
            ))
        unknown_run_keys = sorted(set(run) - _ALLOWED_RUN_KEYS - _RETIRED_RUN_KEYS)
        for key in unknown_run_keys:
            issues.append(ValidationIssue(
                code="input.invalid",
                path=f"{run_path}.{key}",
                expected="omitted",
                message=f"Unknown field {key!r} on runs entry.",
            ))

        status = run.get("status", "executed")
        if not isinstance(status, str) or status not in {"executed", "failed", "not_executed"}:
            issues.append(ValidationIssue(
                code="input.invalid",
                path=f"{run_path}.status",
                expected="executed | failed | not_executed",
                message="Run status must be one of: executed, failed, not_executed.",
            ))
            continue
        if status == "not_executed":
            continue

        run_key = run.get("run_key")
        if not isinstance(run_key, str) or not run_key.strip() or len(run_key) > 128:
            issues.append(ValidationIssue(
                code="input.invalid",
                path=f"{run_path}.run_key",
                expected="nonempty string (1..128 chars)",
                message="Each active run requires a unique nonempty run_key.",
            ))
        elif run_key in seen_run_keys:
            issues.append(ValidationIssue(
                code="input.invalid",
                path=f"{run_path}.run_key",
                expected="unique run_key",
                message=f"Duplicate run_key {run_key!r}.",
            ))
        else:
            seen_run_keys.add(run_key)

        for str_key in ("label", "summary"):
            if str_key in run and run[str_key] is not None:
                if type(run[str_key]) is not str or "\x00" in run[str_key]:
                    issues.append(ValidationIssue(
                        code="input.invalid",
                        path=f"{run_path}.{str_key}",
                        expected="string without NUL bytes",
                        message=f"Run {str_key} must be a valid string.",
                    ))

        if "variant" in run and run["variant"] is not None and type(run["variant"]) is not dict:
            issues.append(ValidationIssue(
                code="input.invalid",
                path=f"{run_path}.variant",
                expected="JSON object or omitted",
                message="Run variant must be a JSON object when supplied.",
            ))

        raw_vrr = run.get("variant_run_ref")
        if raw_vrr is not None and (not isinstance(raw_vrr, str) or not raw_vrr.strip()):
            issues.append(ValidationIssue(
                code="input.invalid",
                path=f"{run_path}.variant_run_ref",
                expected="nonempty string",
                message="variant_run_ref must be a nonempty string when supplied.",
            ))
        has_variant_run_ref = bool(raw_vrr)
        has_single_key_reuse = _preflight_run_uses_single_key_eval_reuse(run)
        is_reused_run = has_variant_run_ref or has_single_key_reuse

        if is_reused_run:
            if run.get("implementation_paths") is not None:
                issues.append(ValidationIssue(
                    code="input.invalid",
                    path=f"{run_path}.implementation_paths",
                    expected="omitted",
                    message="Reused Run must omit implementation_paths.",
                ))
            if run.get("local_inputs"):
                issues.append(ValidationIssue(
                    code="input.invalid",
                    path=f"{run_path}.local_inputs",
                    expected="omitted",
                    message="Reused Run must omit local_inputs.",
                ))
            if "baseline" in run and run["baseline"] is not None:
                issues.append(ValidationIssue(
                    code="input.invalid",
                    path=f"{run_path}.baseline",
                    expected="omitted",
                    message="Reused Run must not override baseline.",
                ))
        else:
            explicit_variant_ref = run.get("variant_ref")
            if explicit_variant_ref is not None and (
                not isinstance(explicit_variant_ref, str) or not explicit_variant_ref.strip()
            ):
                issues.append(ValidationIssue(
                    code="input.invalid",
                    path=f"{run_path}.variant_ref",
                    expected="nonempty string",
                    message="variant_ref must be a nonempty string when supplied.",
                ))
            if explicit_variant_ref:
                if "baseline" in run and run["baseline"] is not None:
                    issues.append(ValidationIssue(
                        code="input.invalid",
                        path=f"{run_path}.baseline",
                        expected="omitted",
                        message="Run with explicit variant_ref must not also supply baseline.",
                    ))
            elif "baseline" in run and run["baseline"] is not None:
                issues.extend(_validate_baseline_preflight(run["baseline"], f"{run_path}.baseline"))

            if "implementation_paths" in run and run["implementation_paths"] is not None:
                impl_paths = run["implementation_paths"]
                valid_impl = _valid_implementation_paths_list(impl_paths)
                if valid_impl is None:
                    issues.append(ValidationIssue(
                        code="input.invalid",
                        path=f"{run_path}.implementation_paths",
                        expected="list of distinct canonical paths under implementation/ (or [])",
                        message="implementation_paths must be [] or a list of distinct canonical paths equal to 'implementation' or under 'implementation/'.",
                    ))
                else:
                    for ip_idx, ip in enumerate(valid_impl):
                        hit = _path_hits_implementation_ignore(ip)
                        if hit is not None:
                            issues.append(ValidationIssue(
                                code="input.invalid",
                                path=f"{run_path}.implementation_paths[{ip_idx}]",
                                expected="path outside ignored components",
                                message=f"implementation_paths entry hits ignored component {hit!r}.",
                            ))
                    selected_impl_paths.update(valid_impl)
            elif isinstance(run_key, str):
                omitted_impl_runs.append((idx, run_key))

            if "local_inputs" in run and run["local_inputs"] is not None:
                selections = run["local_inputs"]
                if not isinstance(selections, list) or len(selections) > 100:
                    issues.append(ValidationIssue(
                        code="input.invalid",
                        path=f"{run_path}.local_inputs",
                        expected="list of at most 100 {producer_run_key, artifact_path} objects",
                        message="local_inputs must be a list of at most 100 objects.",
                    ))
                else:
                    seen_local: set[tuple[str, str]] = set()
                    for choice_idx, choice in enumerate(selections):
                        choice_path = f"{run_path}.local_inputs[{choice_idx}]"
                        if (
                            not isinstance(choice, dict)
                            or set(choice) != {"producer_run_key", "artifact_path"}
                            or not all(isinstance(v, str) and v for v in choice.values())
                        ):
                            issues.append(ValidationIssue(
                                code="input.invalid",
                                path=choice_path,
                                expected="{producer_run_key, artifact_path}",
                                message="Each local_inputs item must have exact nonempty strings producer_run_key and artifact_path.",
                            ))
                            continue
                        prod_key = choice["producer_run_key"]
                        art_path = choice["artifact_path"]
                        prod_entry = active_by_key.get(prod_key)
                        if prod_entry is None or prod_entry[0] >= idx:
                            issues.append(ValidationIssue(
                                code="reference.invalid",
                                path=choice_path,
                                expected="earlier run_key in runs",
                                message=f"local_inputs references producer_run_key {prod_key!r}, which must appear strictly earlier in runs.",
                            ))
                            continue
                        _, producer = prod_entry
                        producer_status = producer.get("status", "executed")
                        if (
                            producer.get("variant_run_ref")
                            or _preflight_run_uses_single_key_eval_reuse(producer)
                            or not isinstance(producer_status, str)
                            or producer_status not in {"executed", "failed"}
                        ):
                            issues.append(ValidationIssue(
                                code="reference.invalid",
                                path=choice_path,
                                expected="new executed or failed producer Run",
                                message=f"local_inputs producer {prod_key!r} cannot be a reused or unexecuted Run.",
                            ))
                            continue
                        raw_prod_art = producer.get("artifact_paths")
                        raw_prod_ckpt = producer.get("checkpoint_paths")
                        owned = [
                            *(p for p in (raw_prod_art if isinstance(raw_prod_art, list) else ()) if isinstance(p, str)),
                            *(p for p in (raw_prod_ckpt if isinstance(raw_prod_ckpt, list) else ()) if isinstance(p, str)),
                        ]
                        if art_path not in owned:
                            issues.append(ValidationIssue(
                                code="reference.invalid",
                                path=choice_path,
                                expected="path owned by producer Run",
                                message=f"local_inputs path {art_path!r} is not declared in producer {prod_key!r} artifact_paths or checkpoint_paths.",
                            ))
                            continue
                        try:
                            canonical_art = validate_bundle_relative_path(art_path)
                        except TargetImplementationBundleError:
                            canonical_art = None
                        eff_role = (
                            _declared_path_effective_role(canonical_art, role_overrides)
                            if canonical_art is not None
                            else None
                        )
                        if eff_role not in _LOCAL_INPUT_ALLOWED_ROLES:
                            issues.append(ValidationIssue(
                                code="input.invalid",
                                path=choice_path,
                                expected="retained checkpoint/analysis/data/environment/literature/log asset",
                                message=f"local_inputs path {art_path!r} does not resolve to an allowed retained asset role.",
                            ))
                            continue
                        dedup_key = (prod_key, canonical_art or art_path)
                        if dedup_key in seen_local:
                            issues.append(ValidationIssue(
                                code="input.invalid",
                                path=choice_path,
                                expected="unique local_inputs entry",
                                message="Duplicate local_inputs selection.",
                            ))
                        else:
                            seen_local.add(dedup_key)

            if workspace_root is not None:
                run_ckpt_paths = run.get("checkpoint_paths")
                if isinstance(run_ckpt_paths, list):
                    for cp in run_ckpt_paths:
                        if not isinstance(cp, str):
                            continue
                        try:
                            canonical_cp = validate_bundle_relative_path(cp)
                        except TargetImplementationBundleError:
                            continue
                        eff_role = _declared_path_effective_role(canonical_cp, role_overrides)
                        if eff_role != "checkpoint":
                            issues.append(ValidationIssue(
                                code="input.invalid",
                                path=f"{run_path}.checkpoint_paths",
                                expected="checkpoint-role path",
                                message=f"checkpoint_paths entry {cp!r} has effective role {eff_role!r}, not 'checkpoint'.",
                            ))

        # Validate evaluations[] shape & retired keys on active runs
        evals = run.get("evaluations")
        if evals is not None:
            if not isinstance(evals, list) or len(evals) > _MAX_RUNS:
                issues.append(ValidationIssue(
                    code="input.invalid",
                    path=f"{run_path}.evaluations",
                    expected=f"list of at most {_MAX_RUNS} evaluation objects",
                    message="evaluations must be a list of at most 100 objects.",
                ))
            else:
                for eval_idx, attempt in enumerate(evals):
                    eval_path = f"{run_path}.evaluations[{eval_idx}]"
                    if not isinstance(attempt, dict):
                        issues.append(ValidationIssue(
                            code="input.invalid",
                            path=eval_path,
                            expected="JSON object",
                            message="Each evaluation entry must be a JSON object.",
                        ))
                        continue
                    for retired in sorted(set(attempt) & _RETIRED_EVAL_KEYS):
                        issues.append(ValidationIssue(
                            code="input.invalid",
                            path=f"{eval_path}.{retired}",
                            expected="omitted",
                            message=f"Field {retired!r} is retired or system-derived and forbidden on evaluations.",
                        ))
                    for unknown_key in sorted(set(attempt) - _ALLOWED_EVAL_KEYS - _RETIRED_EVAL_KEYS):
                        issues.append(ValidationIssue(
                            code="input.invalid",
                            path=f"{eval_path}.{unknown_key}",
                            expected="omitted",
                            message=f"Unknown field {unknown_key!r} on evaluation entry.",
                        ))
                    attempt_status = attempt.get("status", "executed")
                    if not isinstance(attempt_status, str) or attempt_status not in {"executed", "failed", "not_executed"}:
                        issues.append(ValidationIssue(
                            code="input.invalid",
                            path=f"{eval_path}.status",
                            expected="executed | failed | not_executed",
                            message="Evaluation status must be executed, failed, or not_executed.",
                        ))
                        continue
                    if "metrics" in attempt and attempt["metrics"] is not None and type(attempt["metrics"]) is not dict:
                        issues.append(ValidationIssue(
                            code="input.invalid",
                            path=f"{eval_path}.metrics",
                            expected="JSON object or omitted",
                            message="Evaluation metrics must be a JSON object when supplied.",
                        ))
                    if workspace_root is not None and attempt_status in {"executed", "failed"} and not attempt.get("evaluation_attempt_ref"):
                        eval_ckpt_paths = attempt.get("checkpoint_paths")
                        if isinstance(eval_ckpt_paths, list):
                            for cp in eval_ckpt_paths:
                                if not isinstance(cp, str):
                                    continue
                                try:
                                    canonical_cp = validate_bundle_relative_path(cp)
                                except TargetImplementationBundleError:
                                    continue
                                eff_role = _declared_path_effective_role(canonical_cp, role_overrides)
                                if eff_role != "checkpoint":
                                    issues.append(ValidationIssue(
                                        code="input.invalid",
                                        path=f"{eval_path}.checkpoint_paths",
                                        expected="checkpoint-role path",
                                        message=f"Evaluation checkpoint_paths entry {cp!r} has effective role {eff_role!r}, not 'checkpoint'.",
                                    ))

    physical_impl_roots = _collapse_physical_roots(selected_impl_paths)
    if physical_impl_roots and omitted_impl_runs and physical_impl_roots != {"implementation"}:
        for idx, run_key in omitted_impl_runs:
            issues.append(ValidationIssue(
                code="input.invalid",
                path=f"runs[{idx}].implementation_paths",
                expected="explicit implementation_paths list (or [])",
                message=f"Run {run_key!r} omits implementation_paths while other active Runs declare specific paths.",
            ))

    return issues


def _check_workspace_retained_product_attribution(
    workspace_root: Path,
    document: dict[str, object],
    work: Sequence[tuple[dict[str, object], dict[str, object] | None]],
) -> list[ValidationIssue]:
    from meta_research.formal_entities import (
        _assigned_work_paths,
        _declared_analysis_retention_paths,
        _root_work_items_from_declared,
    )

    primary = work[0][0]
    try:
        items = _root_work_items_from_declared(
            work=work,
            payload={
                "measurement_ref": "inventory",
                "variant_run_ref": primary.get("variant_run_ref", "primary"),
                "evaluation_attempt_ref": "assessment",
                "metric_result_ref": "result",
            },
            identities={"variant_ref": "inventory", "evaluation_ref": "inventory"},
            declared_runs=document.get("runs"),
            default_forward=document.get("baseline"),
            default_recipe=None,
        )
    except OwnerConflict as error:
        return [ValidationIssue(
            code="input.invalid",
            path="runs",
            expected="valid Run/Evaluation attribution",
            message=getattr(error, "feedback", error.code),
        )]

    assigned = _assigned_work_paths(items)
    declared_analysis = _declared_analysis_retention_paths(document)
    role_overrides = _preflight_role_overrides(document)

    candidates_on_disk: dict[str, str] = {}
    for rel_dir, default_role in _RETAINED_PRODUCT_DIRS:
        dir_path = workspace_root / rel_dir
        try:
            if dir_path.is_symlink() or not dir_path.is_dir():
                continue
            for child in sorted(dir_path.rglob("*")):
                if child.is_symlink() or not child.is_file():
                    continue
                if child.stat().st_size <= 0:
                    continue
                rel_path = child.relative_to(workspace_root).as_posix()
                effective_role = _effective_workspace_role(rel_path, role_overrides) or default_role
                candidates_on_disk[rel_path] = effective_role
        except OSError:
            continue

    for rel_path, role in sorted(role_overrides.items()):
        if role not in _ATTRIBUTED_PRODUCT_ROLES:
            continue
        target_path = workspace_root / rel_path
        try:
            if target_path.is_symlink() or not target_path.exists():
                continue
            if target_path.is_file():
                if target_path.stat().st_size > 0:
                    candidates_on_disk[rel_path] = role
            elif target_path.is_dir():
                for child in sorted(target_path.rglob("*")):
                    if child.is_symlink() or not child.is_file():
                        continue
                    if child.stat().st_size <= 0:
                        continue
                    child_rel = child.relative_to(workspace_root).as_posix()
                    candidates_on_disk[child_rel] = _effective_workspace_role(child_rel, role_overrides) or role
        except OSError:
            continue

    declared_analysis_files = {
        rel_path
        for rel_path in declared_analysis
        if (workspace_root / rel_path).is_file() and not (workspace_root / rel_path).is_symlink()
    }
    unattributed: list[str] = []
    for rel_path, role in sorted(candidates_on_disk.items()):
        if rel_path in TARGET_NOTE_ARTIFACT_PATHS:
            continue
        if role not in _ATTRIBUTED_PRODUCT_ROLES:
            continue
        if role == "analysis" and rel_path in declared_analysis_files:
            continue
        if rel_path in assigned or any(rel_path.startswith(path + "/") for path in assigned):
            continue
        unattributed.append(rel_path)

    if not unattributed:
        return []
    return [ValidationIssue(
        code="input.invalid",
        path="runs",
        expected="explicit Run/Evaluation artifact_paths or Target-level analysis in retained_artifacts",
        message=(
            "Retained research products need an owner: "
            + canonical_json(unattributed[:8])
            + ". Assign these paths via artifact_paths/checkpoint_paths in runs, "
            "or declare standalone analysis files in retained_artifacts with role='analysis'."
        ),
    )]


def validate_retained_artifacts_declaration(document: dict[str, object]) -> list[ValidationIssue]:
    """Validate retained_artifacts[{path, role}] declarations."""
    if "retained_artifacts" not in document:
        return []
    selected = document["retained_artifacts"]
    if selected is None or not isinstance(selected, list):
        return [ValidationIssue(
            code="input.invalid",
            path="retained_artifacts",
            expected="list of {path, role} objects (or omit key)",
            message="retained_artifacts must be a list of exact retained artifact paths and roles (omit if unused, do not pass null).",
        )]
    issues: list[ValidationIssue] = []
    paths: set[str] = set()
    for index, item in enumerate(selected):
        field_path = f"retained_artifacts[{index}]"
        if (
            not isinstance(item, dict)
            or set(item) != {"path", "role"}
            or not isinstance(item.get("role"), str)
            or item["role"] not in RETAINED_ARTIFACT_ROLES
            or not isinstance(item.get("path"), str)
        ):
            issues.append(ValidationIssue(
                code="input.invalid",
                path=field_path,
                expected="{path, role} with role in log|analysis|data|environment|literature|checkpoint",
                message="Each retained_artifacts item must contain exact keys 'path' and 'role'.",
            ))
            continue
        try:
            path = validate_bundle_relative_path(item["path"])
        except TargetImplementationBundleError:
            issues.append(ValidationIssue(
                code="input.invalid",
                path=f"{field_path}.path",
                expected="canonical relative workspace path",
                message="retained_artifacts.path must be a canonical relative workspace path.",
            ))
            continue
        ignore_hit = _path_hits_implementation_ignore(path)
        if ignore_hit is not None:
            issues.append(ValidationIssue(
                code="input.invalid",
                path=f"{field_path}.path",
                expected="path outside implementation/ ignored components",
                message=f"retained_artifacts path under implementation/ hits ignored component {ignore_hit!r}.",
            ))
            continue
        if (
            path in paths
            or path.split("/")[0] in {"inputs", "implementation", "handoff"}
            or path == "outputs"
            or path == "outputs/result.json"
            or path.startswith("outputs/result.json/")
        ):
            issues.append(ValidationIssue(
                code="input.invalid",
                path=f"{field_path}.path",
                expected="unique path outside inputs, implementation, handoff, and outputs/result.json",
                message="retained_artifacts.path must be unique and outside protected directories.",
            ))
            continue
        paths.add(path)
    return issues


def _validate_candidates_section(document: dict[str, object]) -> list[ValidationIssue]:
    if "candidates" not in document or document["candidates"] is None:
        return []
    raw_candidates = document["candidates"]
    if type(raw_candidates) is not dict:
        return [ValidationIssue(
            code="input.invalid",
            path="candidates",
            expected="object with optional datasets, environments, literature lists",
            message="candidates must be a JSON object.",
        )]
    issues: list[ValidationIssue] = []
    for key in sorted(set(raw_candidates) - _ALLOWED_CANDIDATE_GROUPS):
        issues.append(ValidationIssue(
            code="input.invalid",
            path=f"candidates.{key}",
            expected="omitted (allowed: datasets, environments, literature)",
            message=f"Unknown key {key!r} inside candidates.",
        ))

    for group in ("datasets", "environments"):
        if group not in raw_candidates or raw_candidates[group] is None:
            continue
        items = raw_candidates[group]
        if not isinstance(items, list):
            issues.append(ValidationIssue(
                code="input.invalid",
                path=f"candidates.{group}",
                expected="list of candidate declarations",
                message=f"candidates.{group} must be a list.",
            ))
            continue
        allowed = _CANDIDATE_DS_ENV_ALLOWED_KEYS[group]
        src_key, src_prefix = _CANDIDATE_SOURCE_REFS_SPEC[group]
        for idx, cand in enumerate(items):
            cpath = f"candidates.{group}[{idx}]"
            if type(cand) is not dict:
                issues.append(ValidationIssue(
                    code="input.invalid",
                    path=cpath,
                    expected="object with path, summary, and optional source refs/semantic_key/processing",
                    message="Each candidate must be a JSON object.",
                ))
                continue
            if "name" in cand:
                issues.append(ValidationIssue(
                    code="input.invalid",
                    path=f"{cpath}.name",
                    expected="omitted",
                    message="Field 'name' has been removed from candidates; use path and summary (plus optional semantic_key/processing).",
                ))
            for unknown in sorted(set(cand) - allowed - {"name"}):
                issues.append(ValidationIssue(
                    code="input.invalid",
                    path=f"{cpath}.{unknown}",
                    expected="omitted",
                    message=f"Unknown field {unknown!r} on candidates.{group} entry.",
                ))
            raw_p = cand.get("path")
            if not isinstance(raw_p, str) or not raw_p.strip():
                issues.append(ValidationIssue(
                    code="input.invalid",
                    path=f"{cpath}.path",
                    expected="nonempty canonical relative workspace path",
                    message="Candidate path is required.",
                ))
            else:
                try:
                    validate_bundle_relative_path(raw_p)
                except TargetImplementationBundleError:
                    issues.append(ValidationIssue(
                        code="input.invalid",
                        path=f"{cpath}.path",
                        expected="canonical relative workspace path",
                        message="Candidate path must be a canonical relative workspace path.",
                    ))
            raw_sum = cand.get("summary")
            if not isinstance(raw_sum, str) or not raw_sum.strip() or "\x00" in raw_sum:
                issues.append(ValidationIssue(
                    code="input.invalid",
                    path=f"{cpath}.summary",
                    expected="nonempty string",
                    message="Candidate summary is required.",
                ))
            if src_key in cand and cand[src_key] is not None:
                srefs = cand[src_key]
                if not isinstance(srefs, list):
                    issues.append(ValidationIssue(
                        code="input.invalid",
                        path=f"{cpath}.{src_key}",
                        expected=f"list of 0..{_MAX_SOURCE_REFS} unique {src_prefix}* refs",
                        message=f"{src_key} must be a list of strings.",
                    ))
                else:
                    if len(srefs) > _MAX_SOURCE_REFS:
                        issues.append(ValidationIssue(
                            code="input.invalid",
                            path=f"{cpath}.{src_key}",
                            expected=f"at most {_MAX_SOURCE_REFS} refs",
                            message=f"{src_key} exceeds maximum length of {_MAX_SOURCE_REFS}.",
                        ))
                    seen_srefs: set[str] = set()
                    for r_idx, ref in enumerate(srefs):
                        if not isinstance(ref, str) or not ref.startswith(src_prefix) or len(ref) <= len(src_prefix) or ref != ref.strip() or "\x00" in ref:
                            issues.append(ValidationIssue(
                                code="reference.invalid",
                                path=f"{cpath}.{src_key}[{r_idx}]",
                                expected=f"short ref starting with {src_prefix!r}",
                                message=f"Each entry in {src_key} must be a valid {src_prefix}* reference (no workspace shorthand DSL).",
                            ))
                        elif ref in seen_srefs:
                            issues.append(ValidationIssue(
                                code="input.invalid",
                                path=f"{cpath}.{src_key}[{r_idx}]",
                                expected="unique reference",
                                message=f"Duplicate entry in {src_key}.",
                            ))
                        else:
                            seen_srefs.add(ref)
            if "semantic_key" in cand and cand["semantic_key"] is not None:
                sk = cand["semantic_key"]
                if not isinstance(sk, str) or not sk.strip() or "\x00" in sk or len(sk) > 256:
                    issues.append(ValidationIssue(
                        code="input.invalid",
                        path=f"{cpath}.semantic_key",
                        expected="nonempty string (<= 256 chars)",
                        message="semantic_key must be a nonempty string up to 256 characters.",
                    ))
            if "processing" in cand and cand["processing"] is not None:
                proc = cand["processing"]
                if not isinstance(proc, str) or not proc.strip() or "\x00" in proc or len(proc) > 4000:
                    issues.append(ValidationIssue(
                        code="input.invalid",
                        path=f"{cpath}.processing",
                        expected="nonempty string (<= 4000 chars)",
                        message="processing must be a nonempty string up to 4000 characters.",
                    ))

    if "literature" in raw_candidates and raw_candidates["literature"] is not None:
        lit_items = raw_candidates["literature"]
        if not isinstance(lit_items, list):
            issues.append(ValidationIssue(
                code="input.invalid",
                path="candidates.literature",
                expected="list of literature candidate declarations",
                message="candidates.literature must be a list.",
            ))
        else:
            for idx, cand in enumerate(lit_items):
                cpath = f"candidates.literature[{idx}]"
                if type(cand) is not dict:
                    issues.append(ValidationIssue(
                        code="input.invalid",
                        path=cpath,
                        expected="object with summary, fulltext_status, and optional path/paper_id/title/source/record_ref",
                        message="Each literature candidate must be a JSON object.",
                    ))
                    continue
                for unknown in sorted(set(cand) - _CANDIDATE_LITERATURE_ALLOWED_KEYS):
                    issues.append(ValidationIssue(
                        code="input.invalid",
                        path=f"{cpath}.{unknown}",
                        expected="omitted",
                        message=f"Unknown field {unknown!r} on candidates.literature entry.",
                    ))
                raw_sum = cand.get("summary")
                if not isinstance(raw_sum, str) or not raw_sum.strip() or "\x00" in raw_sum:
                    issues.append(ValidationIssue(
                        code="input.invalid",
                        path=f"{cpath}.summary",
                        expected="nonempty string",
                        message="Literature candidate summary is required.",
                    ))
                for opt_str in ("paper_id", "title", "source", "record_ref"):
                    if opt_str in cand and cand[opt_str] is not None:
                        val = cand[opt_str]
                        if not isinstance(val, str) or not val.strip() or "\x00" in val:
                            issues.append(ValidationIssue(
                                code="input.invalid",
                                path=f"{cpath}.{opt_str}",
                                expected="nonempty string",
                                message=f"{opt_str} must be a nonempty string when provided.",
                            ))
                fts = cand.get("fulltext_status")
                if type(fts) is not str or fts not in LITERATURE_FULLTEXT_STATUSES:
                    issues.append(ValidationIssue(
                        code="input.invalid",
                        path=f"{cpath}.fulltext_status",
                        expected="obtained | abstract_only | missing",
                        message="fulltext_status must be 'obtained', 'abstract_only', or 'missing'.",
                    ))
                lit_path = cand.get("path")
                if fts == "obtained":
                    if not isinstance(lit_path, str) or not lit_path.strip():
                        issues.append(ValidationIssue(
                            code="input.invalid",
                            path=f"{cpath}.path",
                            expected="nonempty canonical relative workspace path",
                            message="path is required when fulltext_status is 'obtained'.",
                        ))
                    else:
                        try:
                            validate_bundle_relative_path(lit_path)
                        except TargetImplementationBundleError:
                            issues.append(ValidationIssue(
                                code="input.invalid",
                                path=f"{cpath}.path",
                                expected="canonical relative workspace path",
                                message="Literature candidate path must be a canonical relative workspace path.",
                            ))
                elif lit_path is not None:
                    issues.append(ValidationIssue(
                        code="input.invalid",
                        path=f"{cpath}.path",
                        expected="omitted or null",
                        message="path must be omitted or null unless fulltext_status is 'obtained'.",
                    ))
    return issues


def _validate_barrier_section(value: dict[str, object], barrier_kind: str) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    allowed_top = {barrier_kind, "retained_artifacts", "notes"}
    for key in sorted(set(value) - allowed_top):
        if key == "origin":
            issues.append(ValidationIssue(
                code="input.invalid",
                path="origin",
                expected="omitted",
                message="origin is system-assigned and forbidden in result.json.",
            ))
        else:
            issues.append(ValidationIssue(
                code="input.invalid",
                path=key,
                expected="omitted",
                message=f"Field {key!r} is mutually exclusive with {barrier_kind} or not allowed.",
            ))
    if "notes" in value and value["notes"] is not None and (type(value["notes"]) is not str or "\x00" in value["notes"]):
        issues.append(ValidationIssue(
            code="input.invalid",
            path="notes",
            expected="string or omitted",
            message="notes must be a valid string without NUL bytes.",
        ))
    inner = value[barrier_kind]
    if type(inner) is not dict:
        issues.append(ValidationIssue(
            code="input.invalid",
            path=barrier_kind,
            expected="JSON object with reason and attempted_work",
            message=f"{barrier_kind} must be a JSON object.",
        ))
        return issues
    for key in sorted(set(inner) - _BARRIER_INNER_KEYS):
        if key == "origin":
            issues.append(ValidationIssue(
                code="input.invalid",
                path=f"{barrier_kind}.origin",
                expected="omitted",
                message="origin is system-assigned and forbidden inside result.json.",
            ))
        else:
            issues.append(ValidationIssue(
                code="input.invalid",
                path=f"{barrier_kind}.{key}",
                expected="omitted",
                message=f"Unknown key {key!r} inside {barrier_kind}.",
            ))
    for req_key in ("reason", "attempted_work"):
        raw = inner.get(req_key)
        if (
            type(raw) is not str
            or "\x00" in raw
            or len(raw) > 8192
            or not (1 <= len(raw.strip()) <= 4000)
        ):
            issues.append(ValidationIssue(
                code="input.invalid",
                path=f"{barrier_kind}.{req_key}",
                expected="nonempty string (1..4000 chars)",
                message=f"{barrier_kind}.{req_key} must be a nonempty string of 1..4000 characters without NUL bytes.",
            ))
    for list_key in ("evidence_refs", "required_changes"):
        if list_key not in inner:
            continue
        items = inner[list_key]
        if (
            items is None
            or type(items) is not list
            or len(items) > BUNDLE_PROJECTION_MAX_TUPLE_ITEMS
            or any(
                type(item) is not str
                or "\x00" in item
                or not item.strip()
                or len(item.strip()) > 1024
                or len(item.encode("utf-8")) > 4096
                for item in items
            )
            or len({item.strip() for item in items}) != len(items)
        ):
            issues.append(ValidationIssue(
                code="input.invalid" if list_key == "required_changes" else "reference.invalid",
                path=f"{barrier_kind}.{list_key}",
                expected=f"list of at most {BUNDLE_PROJECTION_MAX_TUPLE_ITEMS} unique nonempty strings (or omit key)",
                message=f"{barrier_kind}.{list_key} must contain at most {BUNDLE_PROJECTION_MAX_TUPLE_ITEMS} unique nonempty strings (omit if unused, do not pass null).",
            ))
    if "artifact_paths" in inner:
        ap = inner["artifact_paths"]
        if ap is None or type(ap) is not list or len(ap) > BUNDLE_PROJECTION_MAX_TUPLE_ITEMS:
            issues.append(ValidationIssue(
                code="input.invalid",
                path=f"{barrier_kind}.artifact_paths",
                expected=f"list of at most {BUNDLE_PROJECTION_MAX_TUPLE_ITEMS} canonical relative paths (or omit key)",
                message=f"{barrier_kind}.artifact_paths must be a list of canonical relative paths (omit if unused, do not pass null).",
            ))
        else:
            seen_ap: set[str] = set()
            for ap_idx, rel in enumerate(ap):
                if type(rel) is not str or not rel.strip():
                    issues.append(ValidationIssue(
                        code="input.invalid",
                        path=f"{barrier_kind}.artifact_paths[{ap_idx}]",
                        expected="canonical relative workspace path",
                        message="Each artifact_paths entry must be a nonempty string.",
                    ))
                    continue
                try:
                    norm = validate_bundle_relative_path(rel)
                except TargetImplementationBundleError:
                    issues.append(ValidationIssue(
                        code="input.invalid",
                        path=f"{barrier_kind}.artifact_paths[{ap_idx}]",
                        expected="canonical relative workspace path",
                        message="artifact_paths entry must be a canonical relative workspace path.",
                    ))
                    continue
                ignore_hit = _path_hits_implementation_ignore(norm)
                if ignore_hit is not None:
                    issues.append(ValidationIssue(
                        code="input.invalid",
                        path=f"{barrier_kind}.artifact_paths[{ap_idx}]",
                        expected="path outside ignored components",
                        message=f"artifact_paths entry hits ignored component {ignore_hit!r}.",
                    ))
                    continue
                if norm in seen_ap:
                    issues.append(ValidationIssue(
                        code="input.invalid",
                        path=f"{barrier_kind}.artifact_paths[{ap_idx}]",
                        expected="unique path",
                        message="Duplicate path in artifact_paths.",
                    ))
                else:
                    seen_ap.add(norm)
    return issues


def validate_target_result_draft_core(
    value: object,
    *,
    max_document_bytes: int | None = None,
    expected_schema: str | None = None,
    check_assessment_evidence: bool = False,
    workspace_root: Path | None = None,
    expected_evaluation_ref: str | None = None,
    required_metric_keys: Sequence[str] = (),
    optional_metric_keys: Sequence[str] = (),
    check_metrics_against_protocol: bool = False,
) -> ResultDraftValidation:
    """Shared non-short-circuit validation core for RM finalizer and `--check-result` CLI."""
    del expected_schema, expected_evaluation_ref
    if type(value) is not dict:
        return ResultDraftValidation(
            issues=(ValidationIssue(code="input.invalid", path=None, expected="JSON object", message="result.json must be a JSON object."),),
            work=(),
            is_semantic_barrier=False,
            encoded=None,
        )
    if max_document_bytes is None:
        from meta_research.target_run_finalizer import TARGET_ROOT_MAX_RESULT_DOCUMENT_BYTES
        max_document_bytes = TARGET_ROOT_MAX_RESULT_DOCUMENT_BYTES

    try:
        validate_target_result_tree(value)
    except OwnerConflict as error:
        details = error.details or {}
        path = str(details.get("path", "")) or None
        category = str(details.get("category", "declaration_error"))
        msg = (
            "technical_capacity: preserve original evidence and report host capacity limit without truncating results"
            if category == "technical_capacity"
            else "declaration_error: ensure valid finite UTF-8 JSON values within depth limits"
        )
        return ResultDraftValidation(
            issues=(ValidationIssue(code="input.invalid", path=path, expected="finite UTF-8 JSON tree", message=msg),),
            work=(),
            is_semantic_barrier="semantic_barrier" in value,
            is_technical_blocker="technical_blocker" in value,
            barrier_kind="semantic_barrier" if "semantic_barrier" in value else ("technical_blocker" if "technical_blocker" in value else None),
            encoded=None,
        )

    issues: list[ValidationIssue] = []
    issues.extend(validate_retained_artifacts_declaration(value))

    present_barriers = [k for k in _BARRIER_KINDS if k in value]
    is_semantic_barrier = "semantic_barrier" in value
    is_technical_blocker = "technical_blocker" in value
    barrier_kind: str | None = present_barriers[0] if len(present_barriers) == 1 else None
    is_barrier = bool(present_barriers)

    work: list[tuple[dict[str, object], dict[str, object] | None]] = []
    metric_failures: list[dict[str, object]] = []
    external_protocol_evaluations: list[dict[str, object]] = []
    run_only = False
    primary_run_key: str | None = None
    primary_attempt_key: str | None = None
    ignored_impl_count = 0
    implementation_effective: str | None = None

    if len(present_barriers) > 1:
        issues.append(ValidationIssue(
            code="input.invalid",
            path=None,
            expected="at most one of semantic_barrier or technical_blocker",
            message="semantic_barrier and technical_blocker are mutually exclusive.",
        ))
        for bkind in present_barriers:
            issues.extend(_validate_barrier_section(value, bkind))
    elif len(present_barriers) == 1:
        issues.extend(_validate_barrier_section(value, present_barriers[0]))
        if workspace_root is not None:
            sym_issues, ignored_impl_count, implementation_effective = _scan_freeze_scope_symlinks(
                workspace_root, value, is_barrier=True, barrier_kind=barrier_kind
            )
            issues.extend(sym_issues)
    else:
        # Normal committed branch
        for retired in sorted(set(value) & _RETIRED_TOP_KEYS):
            issues.append(ValidationIssue(
                code="input.invalid",
                path=retired,
                expected="omitted",
                message=(
                    "origin is system-assigned and forbidden in result.json."
                    if retired == "origin"
                    else f"Top-level field {retired!r} has been retired in the r9 Target result contract."
                ),
            ))
        for unknown in sorted(set(value) - _NORMAL_TOP_KEYS - _RETIRED_TOP_KEYS):
            issues.append(ValidationIssue(
                code="input.invalid",
                path=unknown,
                expected="omitted",
                message=f"Unknown top-level field {unknown!r} in result.json.",
            ))

        if "notes" not in value or type(value["notes"]) is not str or "\x00" in value["notes"] or len(value["notes"]) > 16384:
            issues.append(ValidationIssue(
                code="input.invalid",
                path="notes",
                expected="string (<= 16384 chars, no NUL bytes)",
                message="Normal Target submission requires a top-level 'notes' string.",
            ))

        raw_runs = value.get("runs")
        if not isinstance(raw_runs, list) or not (1 <= len(raw_runs) <= _MAX_RUNS):
            issues.append(ValidationIssue(
                code="input.invalid",
                path="runs",
                expected=f"nonempty list of 1..{_MAX_RUNS} run objects",
                message="Normal Target submission requires a nonempty 'runs' list (1..100).",
            ))

        issues.extend(_validate_candidates_section(value))

        from meta_research.formal_entities import _declared_work, check_primary_metric_keys
        formal_runs_had_error = False
        if isinstance(raw_runs, list) and raw_runs:
            partial_work: list[tuple[dict[str, object], dict[str, object] | None]] = []
            try:
                work = _declared_work(value, partial_work_out=partial_work)
            except OwnerConflict as error:
                formal_runs_had_error = True
                work = partial_work
                issues.append(ValidationIssue(
                    code="input.invalid",
                    path="runs",
                    expected="valid runs declaration",
                    message=getattr(error, "feedback", error.code),
                ))

        if workspace_root is not None:
            sym_issues, ignored_impl_count, implementation_effective = _scan_freeze_scope_symlinks(
                workspace_root, value, is_barrier=False
            )
            issues.extend(sym_issues)
        issues.extend(_check_preflight_runs_and_baseline(value, workspace_root=workspace_root))
        if workspace_root is not None and work and not formal_runs_had_error:
            issues.extend(_check_workspace_retained_product_attribution(workspace_root, value, work))

        if work and check_metrics_against_protocol:
            check = check_primary_metric_keys(
                value,
                work=work,
                required_metric_keys=required_metric_keys,
                optional_metric_keys=optional_metric_keys,
            )
            run_only = check.run_only
            primary_run_key = check.run_key
            primary_attempt_key = check.attempt_key
            required_keys = set(required_metric_keys)
            allowed_keys = required_keys | set(optional_metric_keys)
            role_overrides = _preflight_role_overrides(value)
            for run, attempt in work:
                if attempt is None:
                    continue
                if attempt.get("evaluation_attempt_ref") is not None:
                    attempt_metrics = attempt.get("metrics")
                    if isinstance(attempt_metrics, dict):
                        invalid_values = sorted(
                            str(key)
                            for key, val in attempt_metrics.items()
                            if not isinstance(key, str) or not valid_target_metric_value(val)
                        )
                        if invalid_values:
                            metric_failures.append({
                                "run_key": run["run_key"],
                                "attempt_key": attempt["attempt_key"],
                                "missing_metric_keys": [],
                                "unexpected_metric_keys": [],
                                "invalid_metric_values": invalid_values,
                            })
                    continue
                attempt_metrics = attempt.get("metrics")
                if attempt_metrics is None:
                    attempt_metrics = {}
                is_failed = attempt.get("status") == "failed"
                if not isinstance(attempt_metrics, dict):
                    continue
                if is_failed:
                    invalid_values = sorted(
                        str(key)
                        for key, val in attempt_metrics.items()
                        if not isinstance(key, str) or not valid_target_metric_value(val)
                    )
                    if invalid_values:
                        metric_failures.append({
                            "run_key": run["run_key"],
                            "attempt_key": attempt["attempt_key"],
                            "missing_metric_keys": [],
                            "unexpected_metric_keys": [],
                            "invalid_metric_values": invalid_values,
                        })
                    continue
                metric_keys = set(attempt_metrics)
                missing = sorted(required_keys - metric_keys)
                unexpected = sorted(metric_keys - allowed_keys)
                invalid_values = sorted(
                    str(key)
                    for key, val in attempt_metrics.items()
                    if not isinstance(key, str) or not valid_target_metric_value(val)
                )
                if missing or unexpected or invalid_values:
                    entry: dict[str, object] = {
                        "run_key": run["run_key"],
                        "attempt_key": attempt["attempt_key"],
                        "missing_metric_keys": missing,
                        "unexpected_metric_keys": unexpected,
                    }
                    if invalid_values:
                        entry["invalid_metric_values"] = invalid_values
                    metric_failures.append(entry)
                elif check_assessment_evidence and attempt_metrics == {}:
                    has_summary = qualifying_assessment_summary(attempt.get("summary"))
                    artifact_paths = attempt.get("artifact_paths") or []
                    has_artifact = (
                        workspace_root is not None
                        and isinstance(artifact_paths, list)
                        and any(
                            _workspace_path_qualifying_assessment_artifact(
                                workspace_root, path, role_overrides=role_overrides
                            )
                            for path in artifact_paths
                        )
                    )
                    if not has_summary and not has_artifact:
                        issues.append(ValidationIssue(
                            code="input.invalid",
                            path=f"runs[run_key={run['run_key']}].evaluations[{attempt['attempt_key']}]",
                            expected="nonempty summary or qualifying artifact_paths",
                            message="Executed evaluation with empty/omitted metrics requires a nonempty summary or at least one qualifying artifact.",
                        ))

    encoded: bytes | None = None
    if not issues:
        try:
            encoded = canonical_json(dict(value)).encode("utf-8")
        except (TypeError, ValueError, UnicodeError, RecursionError):
            issues.append(ValidationIssue(
                code="input.invalid",
                path=None,
                expected="canonical UTF-8 JSON",
                message="Failed to encode result.json as canonical UTF-8 JSON.",
            ))
        else:
            if len(encoded) > max_document_bytes:
                issues.append(ValidationIssue(
                    code="input.invalid",
                    path="result_document",
                    expected=f"at most {max_document_bytes} canonical UTF-8 bytes",
                    message=f"technical capacity: {len(encoded)} canonical UTF-8 bytes exceeds limit {max_document_bytes}.",
                ))
                encoded = None

    return ResultDraftValidation(
        issues=tuple(issues),
        work=tuple(work),
        is_semantic_barrier=is_semantic_barrier,
        is_technical_blocker=is_technical_blocker,
        barrier_kind=barrier_kind,
        encoded=encoded,
        metric_failures=tuple(metric_failures),
        external_protocol_evaluations=tuple(external_protocol_evaluations),
        run_only=run_only,
        primary_run_key=primary_run_key,
        primary_attempt_key=primary_attempt_key,
        ignored_implementation_count=ignored_impl_count,
        implementation_effective=implementation_effective,
    )


def validate_target_result_tree(value: object, *, depth: int = 0) -> int:
    from meta_research.target_run_finalizer import TARGET_ROOT_MAX_RESULT_DOCUMENT_BYTES

    failures: list[dict[str, object]] = []
    shape = _target_metric_shape(value, starting_depth=depth, failures=failures)
    if shape is None:
        detail = failures[0]
        capacity = detail["rule"] in {"scientific_depth", "json_encoding_capacity"}
        raise OwnerConflict(
            "target_root_result_document_too_large" if capacity else "target_root_result_document_invalid",
            {"category": "technical_capacity" if capacity else "declaration_error", **detail},
        )
    if shape[1] > TARGET_ROOT_MAX_RESULT_DOCUMENT_BYTES:
        raise OwnerConflict("target_root_result_document_too_large", {
            "category": "technical_capacity", "path": "$", "rule": "canonical_bytes",
            "actual_bytes": shape[1], "limit": TARGET_ROOT_MAX_RESULT_DOCUMENT_BYTES,
        })
    return shape[1]


def _extract_protocol_keys(protocol: object) -> tuple[str | None, list[str], list[str], str | None] | None:
    """Accept both legacy protocol_version_ref dict and 4-key r9 evaluation_protocol."""
    if not isinstance(protocol, dict):
        return None
    if "protocol_version_ref" in protocol and "required_metric_keys" in protocol and "optional_metric_keys" in protocol:
        allowed = {"protocol_version_ref", "required_metric_keys", "optional_metric_keys", "result_schema_ref", "evaluation_ref"}
        if set(protocol) - allowed:
            return None
        pvr = protocol["protocol_version_ref"]
        if not isinstance(pvr, str) or not pvr:
            return None
        if "result_schema_ref" in protocol and (not isinstance(protocol["result_schema_ref"], str) or not protocol["result_schema_ref"]):
            return None
        if "evaluation_ref" in protocol and (not isinstance(protocol["evaluation_ref"], str) or not protocol["evaluation_ref"]):
            return None
        req = protocol["required_metric_keys"]
        opt = protocol["optional_metric_keys"]
        if (
            not isinstance(req, list) or any(not isinstance(x, str) or not x for x in req)
            or not isinstance(opt, list) or any(not isinstance(x, str) or not x for x in opt)
        ):
            return None
        return pvr, list(req), list(opt), protocol.get("evaluation_ref")  # type: ignore[return-value]
    if "required_metrics" in protocol or "optional_metrics" in protocol:
        allowed_4 = {"summary", "required_metrics", "optional_metrics", "stop_rules", "protocol_version_ref", "evaluation_ref"}
        if set(protocol) - allowed_4:
            return None
        req_keys: list[str] = []
        opt_keys: list[str] = []
        for src_name, dst in (("required_metrics", req_keys), ("optional_metrics", opt_keys)):
            raw_list = protocol.get(src_name, [])
            if not isinstance(raw_list, list):
                return None
            for item in raw_list:
                if isinstance(item, str) and item.strip():
                    dst.append(item.strip())
                elif isinstance(item, dict) and isinstance(item.get("key"), str) and item["key"].strip():
                    dst.append(item["key"].strip())
                else:
                    return None
        pvr = protocol.get("protocol_version_ref")
        return (
            pvr if isinstance(pvr, str) and pvr else None,
            req_keys,
            opt_keys,
            protocol.get("evaluation_ref") if isinstance(protocol.get("evaluation_ref"), str) else None,
        )
    return None


def target_execution_context(
    *,
    authority: object,
    target_ref: str,
    graph_ref: str,
    target_spec_hash: str,
    workspace_directory: Path | str | None = None,
    frozen_input_manifest_path: str | None = None,
) -> dict[str, object]:
    from meta_research.target_run_finalizer import (
        TARGET_ROOT_MAX_RESULT_DOCUMENT_BYTES,
    )
    if (authority is None or getattr(authority, "target_ref", None) != target_ref
            or getattr(authority, "graph_ref", None) != graph_ref
            or getattr(authority, "target_spec_hash", None) != target_spec_hash):
        raise OwnerConflict("target_measurement_domain_authority_invalid")
    protocol = authority.measurement_contract.protocol_version
    eval_protocol: dict[str, object] = {
        "summary": getattr(protocol, "description", "") or getattr(protocol, "summary", "") or "",
        "required_metrics": [{"key": k, "description": ""} for k in protocol.required_metric_keys],
        "optional_metrics": [{"key": k, "description": ""} for k in protocol.optional_metric_keys],
        "stop_rules": [],
    }
    draft_check_protocol: dict[str, object] = {
        "protocol_version_ref": authority.identities.protocol_version_ref,
        "result_schema_ref": authority.measurement_contract.result_schema_ref,
        "required_metric_keys": list(protocol.required_metric_keys),
        "optional_metric_keys": list(protocol.optional_metric_keys),
    }
    expected_evaluation_ref = getattr(authority.identities, "evaluation_ref", None)
    if isinstance(expected_evaluation_ref, str) and expected_evaluation_ref:
        draft_check_protocol["evaluation_ref"] = expected_evaluation_ref
    if workspace_directory is not None:
        read_frozen_manifest_argv = target_execution_reading_tools(
            Path(workspace_directory)
        )["read_frozen_manifest_argv"]
    elif frozen_input_manifest_path is not None:
        python = str(Path(sys.executable).absolute())
        read_frozen_manifest_argv = [
            python,
            "-c",
            "import pathlib,sys;sys.stdout.buffer.write(pathlib.Path(sys.argv[1]).read_bytes())",
            str(frozen_input_manifest_path),
        ]
    else:
        read_frozen_manifest_argv = target_execution_reading_tools(
            Path(".")
        )["read_frozen_manifest_argv"]
    return {
        "authority_ref": authority.authority_ref,
        "read_frozen_manifest_argv": read_frozen_manifest_argv,
        "result_draft_check": {
            "argv": [
                str(Path(sys.executable).absolute()), "-m", "meta_research.target_execution_contract",
                "--check-result", canonical_json(draft_check_protocol),
            ],
            "usage": (
                "形成 outputs/result.json 草稿后，从本 Target 工作目录执行此命令做非短路全量自检（不计入正式拒收）。"
                "退出码 0=通过、1=存在声明/指标错误、2=草稿不可读或需 Owner 复核。"
            ),
        },
        "authority_hash": authority.authority_hash,
        "target_spec_hash": authority.target_spec_hash,
        "evaluation_protocol": eval_protocol,
        "measurement_contract": measurement_contract_to_dict(authority.measurement_contract),
        "artifact_limits": {
            "artifact_bytes": None,
            "artifact_set_bytes": None,
            "result_document_bytes": TARGET_ROOT_MAX_RESULT_DOCUMENT_BYTES,
            "result_canonical_bytes": TARGET_ROOT_MAX_RESULT_DOCUMENT_BYTES,
            "scientific_tree_depth": TARGET_METRIC_MAX_DEPTH,
            "storage": "RM streams selected files and directory trees into managed storage; available disk space and actual I/O govern large data and checkpoints.",
            "supported_entries": "regular files and directories, no links; 0o400 read-only hardlinks allowed outside outputs/result.json",
        },
        "result_encoding": "UTF-8 JSON; source bytes retained, semantic hash normalized; JSON integers retain their exact integer type and value",
        "result_schema_policy": "Top-level 3-way mutex: committed (runs, notes, baseline?, retained_artifacts?, candidates?), semantic_barrier, or technical_blocker (never supply origin).",
    }


def target_execution_skill_text() -> str:
    path = Path(__file__).with_name("skills") / "target-execution" / "SKILL.md"
    return (f"Skill source: {path.resolve()}\n"
            "角色方法由 Harness 指令维持；交接正式工作时读 references/formal-work.md，"
            "选择数据与保存原件时读 references/data-preservation.md。"
            "Resolve role reference links relative to this source directory.")


def target_execution_reading_tools(workspace_directory: Path) -> dict[str, object]:
    python = str(Path(sys.executable).absolute())
    read_manifest = (
        "import hashlib,json,pathlib,sys\n"
        "p=json.loads(pathlib.Path(sys.argv[1]).read_bytes())\n"
        "m=pathlib.Path(p['read_only_manifest_path'])\n"
        "if p.get('schema_ref') != 'meta-research/target-root-input-pointer/v1' or not m.is_absolute(): raise ValueError('invalid frozen manifest pointer')\n"
        "b=m.read_bytes()\n"
        "if hashlib.sha256(b).hexdigest() != p['manifest_sha256']: raise ValueError('frozen manifest hash mismatch')\n"
        "sys.stdout.buffer.write(b)"
    )
    return {
        "project_python": python,
        "read_frozen_manifest_argv": [python, "-c", read_manifest, str(workspace_directory / "inputs" / "manifest.json")],
        "usage": "Use this absolute project Python entry without relying on PATH. The manifest command follows inputs/manifest.json and verifies the frozen manifest hash before returning its original bytes.",
    }


def target_execution_reading_prompt(prompt: str, workspace_directory: Path) -> str:
    if not (workspace_directory / "inputs" / "manifest.json").is_file():
        return prompt
    from meta_research.owners.common import canonical_json
    return "Execution reading tools:\n" + canonical_json(target_execution_reading_tools(workspace_directory)) + "\n" + prompt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Non-short-circuit self-check for outputs/result.json against frozen evaluation protocol.")
    parser.add_argument("--check-result", required=True, metavar="PROTOCOL_JSON")
    args = parser.parse_args(argv)
    raw_protocol = args.check_result
    try:
        protocol = json.loads(raw_protocol)
    except (ValueError, RecursionError):
        protocol_path = Path(raw_protocol)
        if protocol_path.is_file():
            try:
                protocol = json.loads(protocol_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, RecursionError):
                parser.error("--check-result needs the JSON from the Target execution contract")
        else:
            parser.error("--check-result needs the JSON from the Target execution contract")
    parsed_proto = _extract_protocol_keys(protocol)
    if parsed_proto is None:
        parser.error("--check-result needs evaluation_protocol (4-key) or protocol_version_ref + metric key lists")
    protocol_version_ref, req_keys, opt_keys, expected_evaluation_ref = parsed_proto

    from meta_research.target_run_finalizer import (
        decode_result_json_bytes,
        read_reserved_target_result_draft_bytes,
    )

    details: dict[str, object] = {}
    if protocol_version_ref is not None:
        details["protocol_version_ref"] = protocol_version_ref
    try:
        raw, _raw_sha256 = read_reserved_target_result_draft_bytes(Path.cwd())
    except OwnerConflict as error:
        details.update(status="draft_unreadable", code=error.code, errors=[], truncated_count=0)
        if feedback := getattr(error, "feedback", None):
            details["feedback"] = feedback
        print(canonical_json(details))
        return 2

    try:
        parsed_value = decode_result_json_bytes(raw)
    except OwnerConflict as error:
        collector = ValidationIssueCollector()
        collector.add("input.invalid", message=getattr(error, "feedback", error.code))
        details.update(status="declaration_invalid", code=error.code, **collector.as_self_check_report())
        print(canonical_json(details))
        return 1

    validation = validate_target_result_draft_core(
        parsed_value,
        check_assessment_evidence=True,
        workspace_root=Path.cwd(),
        expected_evaluation_ref=expected_evaluation_ref,
        required_metric_keys=req_keys,
        optional_metric_keys=opt_keys,
        check_metrics_against_protocol=True,
    )

    collector = ValidationIssueCollector()
    collector.extend(validation.issues)
    for mfail in validation.metric_failures:
        run_k = mfail.get("run_key")
        att_k = mfail.get("attempt_key")
        parts: list[str] = []
        if mfail.get("missing_metric_keys"):
            parts.append(f"missing={mfail['missing_metric_keys']}")
        if mfail.get("unexpected_metric_keys"):
            parts.append(f"unexpected={mfail['unexpected_metric_keys']}")
        if mfail.get("invalid_metric_values"):
            parts.append(f"invalid_values={mfail['invalid_metric_values']}")
        collector.add(
            "input.invalid",
            path=f"runs[run_key={run_k}].evaluations[{att_k}].metrics",
            expected="metrics matching frozen evaluation protocol",
            message="; ".join(parts) or "metric mismatch",
        )

    report = collector.as_self_check_report()
    details.update(report)

    exit_code = 0
    if validation.issues or validation.metric_failures:
        if validation.issues:
            details["status"] = "declaration_invalid"
        else:
            key_failures = [
                item for item in validation.metric_failures
                if item["missing_metric_keys"] or item["unexpected_metric_keys"]
            ]
            details["status"] = "metric_key_mismatch" if key_failures else "metric_value_invalid"
            details["failing_evaluations"] = list(validation.metric_failures)
        exit_code = 1
    elif validation.external_protocol_evaluations:
        details.update(
            status="requires_owner_verification",
            reason="unverified_external_protocol",
            unverified_external_protocol=list(validation.external_protocol_evaluations),
        )
        exit_code = 2
    elif validation.is_technical_blocker:
        details["status"] = "technical_blocker"
    elif validation.is_semantic_barrier:
        details["status"] = "semantic_barrier"
    elif validation.run_only:
        details.update(
            status="no_completed_assessment",
            run_key=validation.primary_run_key,
            attempt_key=validation.primary_attempt_key,
        )
    else:
        details.update(
            status="keys_match",
            run_key=validation.primary_run_key,
            attempt_key=validation.primary_attempt_key,
        )

    print(canonical_json(details))
    if validation.ignored_implementation_count > 0:
        eff = validation.implementation_effective or "present"
        print(canonical_json({
            "local_ignored_implementation_summary": {
                "ignored_count": validation.ignored_implementation_count,
                "implementation_effective": eff,
            }
        }))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
