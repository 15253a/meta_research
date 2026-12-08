"""Public, frozen Target input contract and bounded JSON result semantics."""
from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import dataclass
import json
import os
from pathlib import Path
import stat
import sys

from meta_research.bundle_protocol import (
    BUNDLE_PROJECTION_MAX_TUPLE_ITEMS,
    TARGET_METRIC_MAX_DEPTH,
    TargetMetricValue,
    valid_target_metric_value,
    _target_metric_shape,
)
from meta_research.bundle_target_contract import measurement_contract_to_dict
from meta_research.owners.common import OwnerConflict, canonical_json
from meta_research.target_content_issue import TargetContentIssue, check_copied_target_identity
from meta_research.target_implementation_bundle import (
    TargetImplementationBundleError, validate_bundle_relative_path,
)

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
_SEMANTIC_BARRIER_TOP_KEYS = frozenset({
    "semantic_barrier", "retained_artifacts", "notes", "schema_ref",
    "formal_runs", "metrics", "dataset_candidates", "environment_candidates", "literature_candidates",
})
_SEMANTIC_BARRIER_INNER_KEYS = frozenset({
    "reason", "attempted_work", "evidence_refs", "required_changes",
})


@dataclass(frozen=True, slots=True)
class DraftDeclarationIssue:
    code: str
    path: str
    value: object
    detail: str


@dataclass(frozen=True, slots=True)
class ResultDraftValidation:
    issues: tuple[DraftDeclarationIssue, ...]
    work: tuple[tuple[dict[str, object], dict[str, object] | None], ...]
    schema_ref: str | None
    result_disposition: str | None
    normalized_metrics: dict[str, TargetMetricValue]
    is_semantic_barrier: bool
    encoded: bytes | None
    metric_failures: tuple[dict[str, object], ...] = ()
    external_protocol_evaluations: tuple[dict[str, object], ...] = ()
    copied_identity_mismatch: dict[str, object] | None = None
    run_only: bool = False
    primary_run_key: str | None = None
    primary_attempt_key: str | None = None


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
    """Resolve effective role for an explicitly declared path matching freezer precedence.

    Precedence matches target_run_finalizer._system_target_completion_handoff:
    1. Exact match in retained_artifacts (role_overrides[relative_path])
    2. Conventional directory role (outputs/checkpoints, outputs/data, outputs/analysis,
       outputs/environments, outputs/literature, logs)
    3. Nearest ancestor override in role_overrides (for paths outside conventional dirs)
    """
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
    """Safe single-key eval-reuse detector that never crashes on malformed JSON types."""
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
    """Collapse nested paths to physical capture roots, matching _physical_capture_declarations."""
    return {
        path for path in paths
        if not any(path.startswith(ancestor + "/") for ancestor in paths if ancestor != path)
    }


def _check_workspace_retained_product_attribution(
    workspace_root: Path,
    document: dict[str, object],
    work: Sequence[tuple[dict[str, object], dict[str, object] | None]],
) -> list[DraftDeclarationIssue]:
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
            declared_runs=document.get("formal_runs"),
            default_forward=document.get("baseline_forward_contract"),
            default_recipe=document.get("variant_recipe"),
        )
    except OwnerConflict as error:
        return [DraftDeclarationIssue(
            error.code,
            "$.formal_runs",
            "formal work declaration",
            getattr(error, "feedback", error.code),
        )]

    assigned = _assigned_work_paths(items)
    declared_analysis = _declared_analysis_retention_paths(document)
    retained_raw = document.get("retained_artifacts", [])
    role_overrides: dict[str, str] = {}
    if isinstance(retained_raw, list):
        for item in retained_raw:
            if not isinstance(item, dict):
                continue
            rel = item.get("relative_path")
            role = item.get("role")
            if isinstance(rel, str) and isinstance(role, str) and role in RETAINED_ARTIFACT_ROLES:
                try:
                    role_overrides[validate_bundle_relative_path(rel)] = role
                except TargetImplementationBundleError:
                    continue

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
    return [DraftDeclarationIssue(
        "target_root_commit_domain_invalid",
        "$.formal_runs",
        unattributed[:8],
        "Retained research products need their actual Run or Evaluation owner: "
        + canonical_json(unattributed[:8])
        + ". Assign these exact paths with artifact_paths or checkpoint_paths in $.formal_runs, "
        + "or declare standalone Target-level reading/synthesis notes in $.retained_artifacts with role='analysis'.",
    )]


_CONVENTIONAL_FREEZE_OPTIONAL_DIRS = (
    "outputs/data",
    "outputs/checkpoints",
    "outputs/analysis",
    "outputs/environments",
    "outputs/literature",
    "logs",
)
_LOCAL_INPUT_ALLOWED_ROLES = frozenset({"checkpoint", "analysis", "data", "environment", "literature", "log"})


def _preflight_role_overrides(document: dict[str, object]) -> dict[str, str]:
    retained_raw = document.get("retained_artifacts", [])
    overrides: dict[str, str] = {}
    if isinstance(retained_raw, list):
        for item in retained_raw:
            if not isinstance(item, dict):
                continue
            rel = item.get("relative_path")
            role = item.get("role")
            if isinstance(rel, str) and isinstance(role, str) and role in RETAINED_ARTIFACT_ROLES:
                try:
                    overrides[validate_bundle_relative_path(rel)] = role
                except TargetImplementationBundleError:
                    continue
    return overrides


def _valid_implementation_paths_list(paths: object) -> list[str] | None:
    if not isinstance(paths, list) or not paths:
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


def _scan_freeze_scope_symlinks(
    workspace_root: Path,
    document: dict[str, object],
    *,
    is_barrier: bool,
) -> list[DraftDeclarationIssue]:
    """Scan exact completion freeze scope without following symlinks (POSIX dir_fd + O_NOFOLLOW)."""
    issues: list[DraftDeclarationIssue] = []
    seen_symlinks: set[str] = set()
    seen_non_dir_ancestors: set[tuple[str, str]] = set()
    scanned_dirs: set[str] = set()

    def record_symlink_target(rel_path: str, target: str) -> None:
        if rel_path in seen_symlinks:
            return
        seen_symlinks.add(rel_path)
        issues.append(DraftDeclarationIssue(
            "target_root_artifact_symlink_forbidden",
            "$artifact",
            rel_path,
            f"symlink {rel_path!r} -> {target!r} is forbidden inside the completion freeze scope; "
            "replace with a regular file or directory, or remove the symlink before completing",
        ))

    def record_non_dir_ancestor(rel_path: str, prefix: str, field: str) -> None:
        key = (rel_path, prefix)
        if key in seen_non_dir_ancestors:
            return
        seen_non_dir_ancestors.add(key)
        issues.append(DraftDeclarationIssue(
            "target_root_artifact_type_unsupported",
            field,
            rel_path,
            f"declared path {rel_path!r} cannot be traversed because ancestor {prefix!r} is not a directory",
        ))

    retained_paths: list[tuple[str, str]] = []
    retained_raw = document.get("retained_artifacts", [])
    if isinstance(retained_raw, list):
        for idx, item in enumerate(retained_raw):
            if isinstance(item, dict) and isinstance(item.get("relative_path"), str):
                try:
                    retained_paths.append((
                        validate_bundle_relative_path(item["relative_path"]),
                        f"$.retained_artifacts[{idx}].relative_path",
                    ))
                except TargetImplementationBundleError:
                    continue

    selected_impl_paths: list[tuple[str, str]] = []
    has_omitted_impl_non_reused = False
    if not is_barrier:
        runs = document.get("formal_runs")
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
                raw_impl = run.get("implementation_paths")
                if raw_impl is None:
                    has_omitted_impl_non_reused = True
                    continue
                valid_paths = _valid_implementation_paths_list(raw_impl)
                if valid_paths:
                    for p in valid_paths:
                        selected_impl_paths.append((p, f"$.formal_runs[{idx}].implementation_paths"))
        elif (
            "formal_runs" not in document
            and isinstance(document.get("metrics"), dict)
            and bool(document["metrics"])
            and not document.get("variant_run_ref")
        ):
            has_omitted_impl_non_reused = True

    def run_scans(scan_fn) -> None:
        if is_barrier:
            scan_fn("implementation", require_exists=False)
            for rel, field in retained_paths:
                scan_fn(rel, require_exists=False, missing_field=field, report_non_dir_ancestor=True)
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
                )
        elif has_omitted_impl_non_reused:
            scan_fn("implementation", require_exists=True, require_dir=True, missing_field="$artifact")
        else:
            scan_fn("implementation", require_exists=False)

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
            return issues

        def record_symlink_fd(rel_path: str, name: str, parent_fd: int) -> None:
            if rel_path in seen_symlinks:
                return
            try:
                target = os.readlink(name, dir_fd=parent_fd)
            except OSError:
                target = "<unreadable>"
            record_symlink_target(rel_path, target)

        def walk_dir_fd(initial_fd: int, initial_rel: str) -> None:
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
                    child_rel = f"{dir_rel}/{name}"
                    try:
                        child_st = os.lstat(name, dir_fd=dir_fd)
                    except OSError:
                        continue
                    if stat.S_ISLNK(child_st.st_mode):
                        record_symlink_fd(child_rel, name, dir_fd)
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
                                record_symlink_fd(child_rel, name, dir_fd)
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
            missing_field: str = "$artifact",
            report_non_dir_ancestor: bool = False,
        ) -> None:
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
                            issues.append(DraftDeclarationIssue(
                                "target_root_artifact_missing",
                                missing_field,
                                rel_path,
                                f"declared path {rel_path!r} does not exist in workspace (missing {prefix!r})",
                            ))
                        return
                    except OSError:
                        try:
                            st = os.lstat(part, dir_fd=cur_fd)
                        except FileNotFoundError:
                            if require_exists:
                                issues.append(DraftDeclarationIssue(
                                    "target_root_artifact_missing",
                                    missing_field,
                                    rel_path,
                                    f"declared path {rel_path!r} does not exist in workspace (missing {prefix!r})",
                                ))
                            return
                        except OSError:
                            return
                        if stat.S_ISLNK(st.st_mode):
                            record_symlink_fd(prefix, part, cur_fd)
                        elif not stat.S_ISDIR(st.st_mode):
                            if report_non_dir_ancestor:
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
                        issues.append(DraftDeclarationIssue(
                            "target_root_artifact_missing",
                            missing_field,
                            rel_path,
                            f"declared path {rel_path!r} does not exist in workspace (missing {rel_path!r})",
                        ))
                    return
                except OSError:
                    return
                if stat.S_ISLNK(leaf_st.st_mode):
                    record_symlink_fd(rel_path, leaf, cur_fd)
                    return
                if not stat.S_ISDIR(leaf_st.st_mode):
                    if require_dir:
                        issues.append(DraftDeclarationIssue(
                            "target_root_artifact_missing",
                            missing_field,
                            rel_path,
                            f"default implementation path {rel_path!r} must be a directory, not a non-directory entry",
                        ))
                    return
                if rel_path in scanned_dirs:
                    return
                try:
                    leaf_fd = os.open(leaf, comp_dir_flags, dir_fd=cur_fd)
                except FileNotFoundError:
                    if require_exists:
                        issues.append(DraftDeclarationIssue(
                            "target_root_artifact_missing",
                            missing_field,
                            rel_path,
                            f"declared path {rel_path!r} does not exist in workspace (missing {rel_path!r})",
                        ))
                    return
                except OSError:
                    try:
                        retry_st = os.lstat(leaf, dir_fd=cur_fd)
                    except OSError:
                        return
                    if stat.S_ISLNK(retry_st.st_mode):
                        record_symlink_fd(rel_path, leaf, cur_fd)
                    elif require_dir and not stat.S_ISDIR(retry_st.st_mode):
                        issues.append(DraftDeclarationIssue(
                            "target_root_artifact_missing",
                            missing_field,
                            rel_path,
                            f"default implementation path {rel_path!r} must be a directory, not a non-directory entry",
                        ))
                    return
                try:
                    if close_cur:
                        os.close(cur_fd)
                        close_cur = False
                except Exception:
                    os.close(leaf_fd)
                    raise
                walk_dir_fd(leaf_fd, rel_path)
            finally:
                if close_cur:
                    os.close(cur_fd)

        try:
            run_scans(scan_path_posix)
        finally:
            os.close(root_fd)
        return issues

    def record_symlink_path(rel_path: str, fs_path: Path) -> None:
        if rel_path in seen_symlinks:
            return
        try:
            target = os.readlink(fs_path)
        except OSError:
            target = "<unreadable>"
        record_symlink_target(rel_path, target)

    def scan_path_fallback(
        rel_path: str,
        *,
        require_exists: bool = False,
        require_dir: bool = False,
        missing_field: str = "$artifact",
        report_non_dir_ancestor: bool = False,
    ) -> None:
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
                    issues.append(DraftDeclarationIssue(
                        "target_root_artifact_missing",
                        missing_field,
                        rel_path,
                        f"declared path {rel_path!r} does not exist in workspace (missing {prefix!r})",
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
                record_symlink_path(prefix, cur)
                return
            if idx < len(parts) - 1 and not stat.S_ISDIR(st.st_mode):
                if report_non_dir_ancestor:
                    record_non_dir_ancestor(rel_path, prefix, missing_field)
                return
            last_stat = st
        if last_stat is None or not stat.S_ISDIR(last_stat.st_mode):
            if require_dir:
                issues.append(DraftDeclarationIssue(
                    "target_root_artifact_missing",
                    missing_field,
                    rel_path,
                    f"default implementation path {rel_path!r} must be a directory, not a non-directory entry",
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
                        child_rel = f"{dir_rel}/{entry.name}"
                        try:
                            if entry.is_symlink():
                                record_symlink_path(child_rel, Path(entry.path))
                            elif entry.is_dir(follow_symlinks=False):
                                stack.append((Path(entry.path), child_rel))
                        except OSError:
                            continue
            except OSError:
                continue

    run_scans(scan_path_fallback)
    return issues


def _validate_method_envelope_preflight(forward: object, field_path: str) -> list[DraftDeclarationIssue]:
    from meta_research.baseline_identity import BASELINE_METHOD_REJECTION_FEEDBACK, _method_envelope

    if not isinstance(forward, dict) or not forward:
        return [DraftDeclarationIssue(
            "target_formal_variant_declaration_invalid",
            field_path,
            forward,
            "baseline_forward_contract must be a nonempty JSON object specifying baseline_ref or (method_key, method_version[, method_contract])",
        )]
    try:
        envelope = _method_envelope(forward)
    except OwnerConflict as error:
        return [DraftDeclarationIssue(
            error.code,
            field_path,
            forward,
            BASELINE_METHOD_REJECTION_FEEDBACK.get(error.code, error.code),
        )]
    if envelope is None:
        return [DraftDeclarationIssue(
            "baseline_method_identity_required",
            field_path,
            forward,
            BASELINE_METHOD_REJECTION_FEEDBACK["baseline_method_identity_required"],
        )]
    return []


def _check_preflight_formal_runs_and_method_contract(
    document: dict[str, object],
    *,
    workspace_root: Path | None,
) -> list[DraftDeclarationIssue]:
    """Preflight checks for Baseline/Variant attribution, implementation_paths, reuse exclusions, local_inputs, and checkpoint roles."""
    from meta_research.formal_entities import explicit_unexecuted_root_evidence

    issues: list[DraftDeclarationIssue] = []
    default_forward = document.get("baseline_forward_contract")
    default_recipe = document.get("variant_recipe")
    if "baseline_forward_contract" in document and default_forward is not None:
        issues.extend(
            _validate_method_envelope_preflight(
                default_forward, "$.baseline_forward_contract"
            )
        )

    explicit_unexecuted = explicit_unexecuted_root_evidence(document) is not None

    if "formal_runs" not in document:
        if (
            not explicit_unexecuted
            and isinstance(document.get("metrics"), dict)
            and bool(document["metrics"])
        ):
            raw_vrr = document.get("variant_run_ref")
            raw_vr = document.get("variant_ref")
            if raw_vrr is not None and (not isinstance(raw_vrr, str) or not raw_vrr.strip()):
                issues.append(DraftDeclarationIssue(
                    "target_formal_reused_run_invalid",
                    "$.variant_run_ref",
                    raw_vrr,
                    "variant_run_ref must be a nonempty string when supplied",
                ))
            if raw_vr is not None and (not isinstance(raw_vr, str) or not raw_vr.strip()):
                issues.append(DraftDeclarationIssue(
                    "target_formal_variant_declaration_invalid",
                    "$.variant_ref",
                    raw_vr,
                    "variant_ref must be a nonempty string when supplied",
                ))
            if raw_vrr or raw_vr:
                if default_forward is not None or default_recipe is not None:
                    issues.append(DraftDeclarationIssue(
                        "target_formal_variant_declaration_invalid",
                        "$",
                        "primary",
                        "Summary-only result draft must not combine variant_ref or variant_run_ref with baseline_forward_contract or variant_recipe",
                    ))
            elif default_forward is None or not isinstance(default_recipe, dict) or not default_recipe:
                issues.append(DraftDeclarationIssue(
                    "target_formal_variant_declaration_invalid",
                    "$",
                    "primary",
                    "Summary-only result draft requires Baseline/Variant attribution: supply both baseline_forward_contract and a nonempty variant_recipe, or supply an existing variant_ref or variant_run_ref",
                ))
        return issues

    runs = document.get("formal_runs")
    if not isinstance(runs, list):
        return issues

    role_overrides = _preflight_role_overrides(document)
    active_by_key: dict[str, tuple[int, dict[str, object]]] = {}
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
        if not isinstance(run, dict):
            continue
        status = run.get("status", "executed")
        if not isinstance(status, str) or status not in {"executed", "failed"}:
            continue
        run_key = run.get("run_key")
        run_path = f"$.formal_runs[{idx}]"
        raw_vrr = run.get("variant_run_ref")
        if raw_vrr is not None and (not isinstance(raw_vrr, str) or not raw_vrr.strip()):
            issues.append(DraftDeclarationIssue(
                "target_formal_reused_run_invalid",
                f"{run_path}.variant_run_ref",
                raw_vrr,
                f"Run {run_key!r} variant_run_ref must be a nonempty string when supplied",
            ))
        has_variant_run_ref = bool(raw_vrr)
        has_single_key_reuse = _preflight_run_uses_single_key_eval_reuse(run)
        is_reused_run = has_variant_run_ref or has_single_key_reuse

        if is_reused_run:
            if run.get("implementation_paths") is not None:
                issues.append(DraftDeclarationIssue(
                    "target_formal_reused_run_input_mismatch",
                    f"{run_path}.implementation_paths",
                    run.get("implementation_paths"),
                    f"Reused Run {run_key!r} (variant_run_ref / reused evaluation_attempt_ref) must omit implementation_paths",
                ))
            if run.get("local_inputs"):
                issues.append(DraftDeclarationIssue(
                    "target_formal_reused_run_input_mismatch",
                    f"{run_path}.local_inputs",
                    run.get("local_inputs"),
                    f"Reused Run {run_key!r} (variant_run_ref / reused evaluation_attempt_ref) must omit local_inputs",
                ))
            if run.get("baseline_forward_contract") is not None or run.get("variant_recipe") is not None:
                issues.append(DraftDeclarationIssue(
                    "target_formal_variant_declaration_invalid",
                    run_path,
                    run_key,
                    f"Reused Run {run_key!r} must not combine variant_run_ref / reused evaluation_attempt_ref with per-run baseline_forward_contract or variant_recipe",
                ))
        else:
            explicit_variant_ref = run.get("variant_ref")
            explicit_forward = run.get("baseline_forward_contract")
            explicit_recipe = run.get("variant_recipe")
            if explicit_variant_ref is not None and (
                not isinstance(explicit_variant_ref, str) or not explicit_variant_ref.strip()
            ):
                issues.append(DraftDeclarationIssue(
                    "target_formal_variant_declaration_invalid",
                    f"{run_path}.variant_ref",
                    explicit_variant_ref,
                    f"Run {run_key!r} variant_ref must be a nonempty string when supplied",
                ))
            if explicit_variant_ref:
                if explicit_forward is not None or explicit_recipe is not None:
                    issues.append(DraftDeclarationIssue(
                        "target_formal_variant_declaration_invalid",
                        run_path,
                        run_key,
                        f"Run {run_key!r} must not combine explicit variant_ref with per-run baseline_forward_contract or variant_recipe",
                    ))
            elif not explicit_unexecuted:
                if explicit_forward is not None:
                    issues.extend(
                        _validate_method_envelope_preflight(
                            explicit_forward,
                            f"{run_path}.baseline_forward_contract",
                        )
                    )
                # Exact parity with formal_entities._variant_declaration:
                # top-level variant_recipe applies ONLY when both per-run
                # baseline_forward_contract and per-run variant_recipe are omitted.
                effective_forward = explicit_forward if explicit_forward is not None else default_forward
                effective_recipe = explicit_recipe
                if effective_recipe is None and explicit_forward is None and "variant_recipe" not in run:
                    effective_recipe = default_recipe
                if effective_forward is None:
                    issues.append(DraftDeclarationIssue(
                        "target_formal_variant_declaration_invalid",
                        run_path,
                        run_key,
                        f"Run {run_key!r} has no Baseline/Variant attribution: declare baseline_forward_contract "
                        "(on this Run or at top-level of outputs/result.json) together with a nonempty "
                        "variant_recipe, or supply an existing variant_ref, variant_run_ref, or reused evaluation_attempt_ref",
                    ))
                elif not isinstance(effective_recipe, dict) or not effective_recipe:
                    issues.append(DraftDeclarationIssue(
                        "target_formal_variant_declaration_invalid",
                        f"{run_path}.variant_recipe",
                        effective_recipe,
                        f"Run {run_key!r} has an incomplete Baseline/Variant declaration: variant_recipe must be "
                        "a nonempty JSON object (top-level variant_recipe is inherited only when per-run "
                        "baseline_forward_contract and variant_recipe are both omitted)",
                    ))

            impl_paths = run.get("implementation_paths")
            if impl_paths is not None:
                valid_impl = _valid_implementation_paths_list(impl_paths)
                if valid_impl is None:
                    issues.append(DraftDeclarationIssue(
                        "target_formal_implementation_paths_invalid",
                        f"{run_path}.implementation_paths",
                        impl_paths,
                        f"implementation_paths for Run {run_key!r} must be a nonempty list of distinct canonical paths equal to 'implementation' or under 'implementation/'",
                    ))
                else:
                    selected_impl_paths.update(valid_impl)
            elif isinstance(run_key, str):
                omitted_impl_runs.append((idx, run_key))

            # Validate local_inputs on non-reused runs (matching formal_run_bindings.py:111-179)
            if "local_inputs" in run and run["local_inputs"] is not None:
                selections = run["local_inputs"]
                if not isinstance(selections, list) or len(selections) > 100:
                    issues.append(DraftDeclarationIssue(
                        "target_formal_local_input_invalid",
                        f"{run_path}.local_inputs",
                        selections,
                        f"local_inputs for Run {run_key!r} must be a list of at most 100 objects with producer_run_key and artifact_path",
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
                            issues.append(DraftDeclarationIssue(
                                "target_formal_local_input_invalid",
                                choice_path,
                                choice,
                                f"Each local_inputs item in Run {run_key!r} must be an object with exact nonempty strings producer_run_key and artifact_path",
                            ))
                            continue
                        prod_key = choice["producer_run_key"]
                        art_path = choice["artifact_path"]
                        prod_entry = active_by_key.get(prod_key)
                        if prod_entry is None or prod_entry[0] >= idx:
                            issues.append(DraftDeclarationIssue(
                                "target_formal_local_input_order_invalid",
                                choice_path,
                                choice,
                                f"Run {run_key!r} local_inputs references producer_run_key {prod_key!r}, which must appear strictly earlier in $.formal_runs",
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
                            issues.append(DraftDeclarationIssue(
                                "target_formal_local_input_producer_invalid",
                                choice_path,
                                choice,
                                f"Run {run_key!r} local_inputs references producer_run_key {prod_key!r}, which is a reused or unexecuted Run (only earlier new executed/failed Runs can produce local_inputs)",
                            ))
                            continue
                        raw_prod_art = producer.get("artifact_paths")
                        raw_prod_ckpt = producer.get("checkpoint_paths")
                        owned = [
                            *(p for p in (raw_prod_art if isinstance(raw_prod_art, list) else ()) if isinstance(p, str)),
                            *(p for p in (raw_prod_ckpt if isinstance(raw_prod_ckpt, list) else ()) if isinstance(p, str)),
                        ]
                        if art_path not in owned:
                            issues.append(DraftDeclarationIssue(
                                "target_formal_local_input_ownership_invalid",
                                choice_path,
                                choice,
                                f"Run {run_key!r} local_inputs path {art_path!r} is not declared in producer {prod_key!r} artifact_paths or checkpoint_paths",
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
                            issues.append(DraftDeclarationIssue(
                                "target_formal_local_input_path_not_bound",
                                choice_path,
                                choice,
                                f"Run {run_key!r} local_inputs path {art_path!r} does not resolve to a retained checkpoint, analysis, data, environment, literature, or log asset",
                            ))
                            continue
                        dedup_key = (prod_key, canonical_art or art_path)
                        if dedup_key in seen_local:
                            issues.append(DraftDeclarationIssue(
                                "target_formal_local_input_invalid",
                                choice_path,
                                choice,
                                f"Run {run_key!r} local_inputs contains duplicate selection {choice!r}",
                            ))
                        else:
                            seen_local.add(dedup_key)

            # Checkpoint role guard: reject non-checkpoint paths in checkpoint_paths
            # (checkpoint-role paths appearing in both checkpoint_paths and artifact_paths are allowed!)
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
                            issues.append(DraftDeclarationIssue(
                                "target_root_commit_domain_invalid",
                                f"{run_path}.checkpoint_paths",
                                cp,
                                f"Run {run_key!r} checkpoint_paths entry {cp!r} has effective role {eff_role!r}, not 'checkpoint'; "
                                "store checkpoints under outputs/checkpoints or declare role='checkpoint' in retained_artifacts",
                            ))
                evals = run.get("evaluations")
                if isinstance(evals, list):
                    for eval_idx, attempt in enumerate(evals):
                        if not isinstance(attempt, dict):
                            continue
                        attempt_status = attempt.get("status", "executed")
                        if (
                            not isinstance(attempt_status, str)
                            or attempt_status not in {"executed", "failed"}
                            or attempt.get("evaluation_attempt_ref")
                        ):
                            continue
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
                                    issues.append(DraftDeclarationIssue(
                                        "target_root_commit_domain_invalid",
                                        f"{run_path}.evaluations[{eval_idx}].checkpoint_paths",
                                        cp,
                                        f"Run {run_key!r}, Evaluation {attempt.get('attempt_key')!r} checkpoint_paths entry {cp!r} "
                                        f"has effective role {eff_role!r}, not 'checkpoint'",
                                    ))

    physical_impl_roots = _collapse_physical_roots(selected_impl_paths)
    if physical_impl_roots and omitted_impl_runs and physical_impl_roots != {"implementation"}:
        for idx, run_key in omitted_impl_runs:
            issues.append(DraftDeclarationIssue(
                "target_formal_implementation_selection_required",
                f"$.formal_runs[{idx}].implementation_paths",
                run_key,
                f"Run {run_key!r} omits implementation_paths while other active Runs declare implementation_paths "
                f"({sorted(physical_impl_roots)!r}); declare implementation_paths explicitly on Run {run_key!r} "
                "because the completion freezer drops the whole implementation/ directory when specific paths are selected",
            ))

    return issues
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


def validate_retained_artifacts_declaration(document: dict[str, object]) -> list[DraftDeclarationIssue]:
    """Validate retention declarations once when decoding a result document."""
    selected = document.get("retained_artifacts", [])
    if not isinstance(selected, list):
        return [DraftDeclarationIssue(
            "target_root_retained_artifacts_invalid",
            "$.retained_artifacts",
            selected,
            "expected a list of exact retained artifact paths and roles",
        )]
    issues: list[DraftDeclarationIssue] = []
    paths: set[str] = set()
    for index, item in enumerate(selected):
        field_path = f"$.retained_artifacts[{index}]"
        if (
            not isinstance(item, dict)
            or set(item) != {"relative_path", "role"}
            or not isinstance(item["role"], str)
            or item["role"] not in RETAINED_ARTIFACT_ROLES
        ):
            issues.append(DraftDeclarationIssue(
                "target_root_retained_artifacts_invalid",
                field_path,
                item,
                "expected relative_path and role (log, analysis, data, environment, literature or checkpoint)",
            ))
            continue
        try:
            path = validate_bundle_relative_path(item["relative_path"])
        except TargetImplementationBundleError:
            issues.append(DraftDeclarationIssue(
                "target_root_retained_artifacts_invalid",
                field_path + ".relative_path",
                item["relative_path"],
                "expected a canonical relative workspace path",
            ))
            continue
        if (
            path in paths
            or path.split("/")[0] in {"inputs", "implementation", "handoff"}
            or path == "outputs"
            or path == "outputs/result.json"
            or path.startswith("outputs/result.json/")
        ):
            issues.append(DraftDeclarationIssue(
                "target_root_retained_artifacts_invalid",
                field_path + ".relative_path",
                path,
                "expected a unique retained path outside protected inputs, implementation, handoff and result paths",
            ))
            continue
        paths.add(path)
    return issues


def _utf8_byte_length(value: str) -> int | None:
    try:
        return len(value.encode("utf-8"))
    except UnicodeError:
        return None


def _validate_semantic_barrier_section(value: dict[str, object]) -> list[DraftDeclarationIssue]:
    issues: list[DraftDeclarationIssue] = []
    for field in ("formal_runs", "dataset_candidates", "environment_candidates", "literature_candidates"):
        if field in value and value[field] != []:
            issues.append(DraftDeclarationIssue(
                "target_root_result_document_invalid",
                f"$.{field}",
                value[field],
                f"semantic_barrier is mutually exclusive with non-empty {field}",
            ))
    if "metrics" in value and value["metrics"] != {}:
        issues.append(DraftDeclarationIssue(
            "target_root_result_document_invalid",
            "$.metrics",
            value["metrics"],
            "semantic_barrier is mutually exclusive with non-empty metrics",
        ))
    for key in sorted(set(value) - _SEMANTIC_BARRIER_TOP_KEYS):
        issues.append(DraftDeclarationIssue(
            "target_root_result_document_invalid",
            f"$.{key}",
            value[key],
            "unknown top-level key alongside semantic_barrier",
        ))
    if "notes" in value and value["notes"] is not None and type(value["notes"]) is not str:
        issues.append(DraftDeclarationIssue(
            "target_root_result_document_invalid",
            "$.notes",
            value["notes"],
            "expected notes to be a string or omitted",
        ))
    sb = value["semantic_barrier"]
    if type(sb) is not dict:
        issues.append(DraftDeclarationIssue(
            "target_root_declaration_invalid",
            "$.semantic_barrier",
            sb,
            "expected a JSON object with reason and attempted_work",
        ))
        return issues
    for key in sorted(set(sb) - _SEMANTIC_BARRIER_INNER_KEYS):
        issues.append(DraftDeclarationIssue(
            "target_root_declaration_invalid",
            f"$.semantic_barrier.{key}",
            sb[key],
            "unknown key inside semantic_barrier",
        ))
    for req_key in ("reason", "attempted_work"):
        raw = sb.get(req_key)
        if (
            type(raw) is not str
            or "\x00" in raw
            or len(raw) > 8192
            or not (1 <= len(raw.strip()) <= 4000)
        ):
            issues.append(DraftDeclarationIssue(
                "target_root_declaration_invalid",
                f"$.semantic_barrier.{req_key}",
                raw,
                "expected a nonempty string of 1..4000 characters without NUL bytes",
            ))
    for list_key in ("evidence_refs", "required_changes"):
        if list_key not in sb:
            continue
        items = sb[list_key]
        if (
            type(items) is not list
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
            issues.append(DraftDeclarationIssue(
                "target_root_declaration_invalid",
                f"$.semantic_barrier.{list_key}",
                items,
                f"expected a list of at most {BUNDLE_PROJECTION_MAX_TUPLE_ITEMS} unique nonempty strings without NUL bytes",
            ))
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
    """Shared validation core for both RM finalizer and `--check-result` CLI."""
    if type(value) is not dict:
        return ResultDraftValidation(
            issues=(DraftDeclarationIssue("target_root_result_document_invalid", "$", value, "expected a JSON object"),),
            work=(),
            schema_ref=None,
            result_disposition=None,
            normalized_metrics={},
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
        path = str(details.get("path", "$"))
        code = error.code
        if code == "target_root_result_document_invalid" and path.startswith('$["metrics"]'):
            code = "target_root_result_metrics_invalid"
        category = str(details.get("category", "declaration_error"))
        detail = (
            category + ": " + str(details) + "; preserve the original evidence; "
            + (
                "report the host capacity limitation without truncating results or rerunning experiments"
                if category == "technical_capacity"
                else "correct this field to a finite, UTF-8 JSON value"
            )
        )
        return ResultDraftValidation(
            issues=(DraftDeclarationIssue(code, path, details.get("actual_type", "result document"), detail),),
            work=(),
            schema_ref=None,
            result_disposition=None,
            normalized_metrics={},
            is_semantic_barrier="semantic_barrier" in value,
            encoded=None,
        )

    issues = validate_retained_artifacts_declaration(value)
    schema_ref = value.get("schema_ref")
    if isinstance(schema_ref, str):
        schema_ref = schema_ref.strip()
    if schema_ref is not None:
        size = _utf8_byte_length(schema_ref) if type(schema_ref) is str else None
        if type(schema_ref) is not str or not schema_ref or size is None or size > 256:
            issues.append(DraftDeclarationIssue(
                "target_root_result_document_invalid",
                "$.schema_ref",
                schema_ref,
                "expected a nonempty string of at most 256 UTF-8 bytes, or omission",
            ))

    copied_identity_mismatch: dict[str, object] | None = None
    if expected_schema is not None and schema_ref is not None:
        try:
            check_copied_target_identity(value, "schema_ref", expected_schema)
        except TargetContentIssue as conflict:
            copied_identity_mismatch = {
                "status": "copied_identity_mismatch",
                "code": conflict.code,
                "path": "$.schema_ref",
                "expected": expected_schema,
                "supplied": schema_ref,
                "feedback": conflict.feedback,
            }

    is_barrier = "semantic_barrier" in value
    disposition = value.get("result_disposition")
    if isinstance(disposition, str):
        disposition = disposition.strip()
    work: list[tuple[dict[str, object], dict[str, object] | None]] = []
    normalized: dict[str, TargetMetricValue] = {}
    metric_failures: list[dict[str, object]] = []
    external_protocol_evaluations: list[dict[str, object]] = []
    run_only = False
    primary_run_key: str | None = None
    primary_attempt_key: str | None = None

    if is_barrier:
        issues.extend(_validate_semantic_barrier_section(value))
        if workspace_root is not None:
            issues.extend(_scan_freeze_scope_symlinks(workspace_root, value, is_barrier=True))
        disposition = None
    else:
        if disposition is not None:
            size = _utf8_byte_length(disposition) if type(disposition) is str else None
            if type(disposition) is not str or not disposition or size is None or size > 256:
                issues.append(DraftDeclarationIssue(
                    "target_root_result_document_invalid",
                    "$.result_disposition",
                    disposition,
                    "expected a nonempty string of at most 256 UTF-8 bytes, or omission",
                ))
        from meta_research.formal_entities import (
            _declared_work, check_primary_metric_keys, explicit_unexecuted_root_evidence,
        )

        metrics = value.get("metrics")
        explicit_work = False
        formal_runs_had_error = False
        if "formal_runs" in value or isinstance(metrics, dict):
            try:
                work = _declared_work(value)
                explicit_work = isinstance(value.get("formal_runs"), list) and bool(value["formal_runs"])
            except OwnerConflict as error:
                formal_runs_had_error = True
                issues.append(DraftDeclarationIssue(
                    error.code,
                    "$.formal_runs",
                    "formal work declaration",
                    getattr(error, "feedback", error.code),
                ))
        if (
            ("metrics" in value and type(metrics) is not dict)
            or (not metrics and not explicit_work and not formal_runs_had_error)
        ):
            issues.append(DraftDeclarationIssue(
                "target_root_result_document_invalid",
                "$.metrics",
                metrics,
                "expected a nonempty summary metric object unless valid explicit formal_runs provide the actual work; "
                "executed evaluations retain their ProtocolVersion metric requirements",
            ))
        for name, metric in (metrics.items() if type(metrics) is dict else ()):
            size = _utf8_byte_length(name) if type(name) is str else None
            if type(name) is not str or not name or name != name.strip() or size is None or size > 256:
                issues.append(DraftDeclarationIssue(
                    "target_root_result_metrics_invalid",
                    "$.metrics." + str(name),
                    metric,
                    "expected a trimmed metric key of at most 256 UTF-8 bytes and a finite JSON metric value",
                ))
            normalized[name] = metric  # type: ignore[assignment]
        for name in ("dataset_candidates", "environment_candidates"):
            candidates = value.get(name, [])
            if not isinstance(candidates, list):
                issues.append(DraftDeclarationIssue(
                    "target_root_declaration_invalid",
                    "$." + name,
                    candidates,
                    "expected a list of declarations",
                ))
                continue
            for index, candidate in enumerate(candidates):
                path = f"$.{name}[{index}]"
                if not isinstance(candidate, dict):
                    issues.append(DraftDeclarationIssue(
                        "target_root_declaration_invalid",
                        path,
                        candidate,
                        "expected an object with artifact_path, name and purpose",
                    ))
                    continue
                for key in ("artifact_path", "name", "purpose"):
                    item = candidate.get(key)
                    if not isinstance(item, str) or not item.strip():
                        issues.append(DraftDeclarationIssue(
                            "target_root_declaration_invalid",
                            path + "." + key,
                            item,
                            "expected a nonempty string describing the actual research source",
                        ))
                    elif key == "artifact_path":
                        try:
                            validate_bundle_relative_path(item)
                        except TargetImplementationBundleError:
                            issues.append(DraftDeclarationIssue(
                                "target_root_declaration_invalid",
                                path + "." + key,
                                item,
                                "expected a canonical relative workspace path",
                            ))
        lit_candidates = value.get("literature_candidates", [])
        if not isinstance(lit_candidates, list):
            issues.append(DraftDeclarationIssue(
                "target_root_declaration_invalid",
                "$.literature_candidates",
                lit_candidates,
                "expected a list of declarations",
            ))
        else:
            for index, candidate in enumerate(lit_candidates):
                path = f"$.literature_candidates[{index}]"
                if not isinstance(candidate, dict):
                    issues.append(DraftDeclarationIssue(
                        "target_root_declaration_invalid",
                        path,
                        candidate,
                        "expected an object with title, source, fulltext_status, reading_summary and optional artifact_path",
                    ))
                    continue
                for key in ("title", "source", "reading_summary"):
                    item = candidate.get(key)
                    if not isinstance(item, str) or not item.strip():
                        issues.append(DraftDeclarationIssue(
                            "target_root_declaration_invalid",
                            path + "." + key,
                            item,
                            "expected a nonempty string describing the literature candidate",
                        ))
                if "record_ref" in candidate and candidate["record_ref"] is not None:
                    rec = candidate["record_ref"]
                    if not isinstance(rec, str) or not rec.strip():
                        issues.append(DraftDeclarationIssue(
                            "target_root_declaration_invalid",
                            path + ".record_ref",
                            rec,
                            "expected a nonempty string record_ref when provided",
                        ))
                fulltext_status = candidate.get("fulltext_status")
                if type(fulltext_status) is not str or fulltext_status not in {"obtained", "missing", "waiting_user"}:
                    issues.append(DraftDeclarationIssue(
                        "target_root_declaration_invalid",
                        path + ".fulltext_status",
                        fulltext_status,
                        "expected fulltext_status to be 'obtained', 'missing', or 'waiting_user'",
                    ))
                artifact_path = candidate.get("artifact_path")
                if fulltext_status == "obtained":
                    if not isinstance(artifact_path, str) or not artifact_path.strip():
                        issues.append(DraftDeclarationIssue(
                            "target_root_declaration_invalid",
                            path + ".artifact_path",
                            artifact_path,
                            "expected a nonempty relative workspace path when fulltext_status is 'obtained'",
                        ))
                    else:
                        try:
                            validate_bundle_relative_path(artifact_path)
                        except TargetImplementationBundleError:
                            issues.append(DraftDeclarationIssue(
                                "target_root_declaration_invalid",
                                path + ".artifact_path",
                                artifact_path,
                                "expected a canonical relative workspace path",
                            ))
                elif artifact_path is not None:
                    issues.append(DraftDeclarationIssue(
                        "target_root_declaration_invalid",
                        path + ".artifact_path",
                        artifact_path,
                        "expected artifact_path to be omitted or null unless fulltext_status is 'obtained'",
                    ))

        if workspace_root is not None:
            issues.extend(_scan_freeze_scope_symlinks(workspace_root, value, is_barrier=False))
        if check_metrics_against_protocol or workspace_root is not None:
            issues.extend(
                _check_preflight_formal_runs_and_method_contract(
                    value, workspace_root=workspace_root
                )
            )
        if (
            workspace_root is not None
            and work
            and not formal_runs_had_error
            and explicit_unexecuted_root_evidence(value) is None
        ):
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
            retained_raw = value.get("retained_artifacts", [])
            role_overrides = {
                item["relative_path"]: item["role"]
                for item in (retained_raw if isinstance(retained_raw, list) else ())
                if isinstance(item, dict)
                and isinstance(item.get("relative_path"), str)
                and isinstance(item.get("role"), str)
            }
            for run, attempt in work:
                if attempt is None:
                    continue
                if attempt.get("evaluation_attempt_ref") is not None:
                    # Historical reuse: skip metric-key check; validate metric values if supplied.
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
                    explicit_eval_ref = attempt.get("evaluation_ref")
                    if explicit_eval_ref is not None and (
                        expected_evaluation_ref is None or explicit_eval_ref != expected_evaluation_ref
                    ):
                        external_protocol_evaluations.append({
                            "run_key": run["run_key"],
                            "attempt_key": attempt["attempt_key"],
                            "evaluation_ref": explicit_eval_ref,
                        })
                    continue
                explicit_eval_ref = attempt.get("evaluation_ref")
                if explicit_eval_ref is not None and (
                    expected_evaluation_ref is None or explicit_eval_ref != expected_evaluation_ref
                ):
                    external_protocol_evaluations.append({
                        "run_key": run["run_key"],
                        "attempt_key": attempt["attempt_key"],
                        "evaluation_ref": explicit_eval_ref,
                    })
                    continue
                attempt_metrics = attempt.get("metrics")
                is_failed = attempt.get("status") == "failed"
                if attempt_metrics is not None and not isinstance(attempt_metrics, dict):
                    continue
                if is_failed:
                    invalid_values = sorted(
                        str(key)
                        for key, val in (attempt_metrics or {}).items()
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
                assert isinstance(attempt_metrics, dict)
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
                        issues.append(DraftDeclarationIssue(
                            "target_formal_evaluation_report_required",
                            f"$.formal_runs[run_key={run['run_key']!r}].evaluations[attempt_key={attempt['attempt_key']!r}]",
                            attempt_metrics,
                            "executed assessment with empty metrics {} requires a nonempty summary (1..4000 chars) "
                            "or at least one non-empty non-Target-note artifact in artifact_paths with role analysis, data, environment, literature, or log",
                        ))

    encoded: bytes | None = None
    if not issues:
        try:
            encoded = canonical_json(dict(value)).encode("utf-8")
        except (TypeError, ValueError, UnicodeError, RecursionError):
            issues.append(DraftDeclarationIssue(
                "target_root_result_document_invalid",
                "$",
                "result document",
                "failed to encode canonical UTF-8 JSON",
            ))
        else:
            if len(encoded) > max_document_bytes:
                issues.append(DraftDeclarationIssue(
                    "target_root_result_document_too_large",
                    "$.result_document",
                    len(encoded),
                    f"technical capacity: {len(encoded)} canonical UTF-8 bytes, limit {max_document_bytes}; "
                    "retain the complete original result and evidence and report this capacity limitation; "
                    "do not truncate values or rerun the experiment",
                ))
                encoded = None

    return ResultDraftValidation(
        issues=tuple(issues),
        work=tuple(work),
        schema_ref=schema_ref if isinstance(schema_ref, str) else None,
        result_disposition=disposition if isinstance(disposition, str) else None,
        normalized_metrics=normalized,
        is_semantic_barrier=is_barrier,
        encoded=encoded,
        metric_failures=tuple(metric_failures),
        external_protocol_evaluations=tuple(external_protocol_evaluations),
        copied_identity_mismatch=copied_identity_mismatch,
        run_only=run_only,
        primary_run_key=primary_run_key,
        primary_attempt_key=primary_attempt_key,
    )

def validate_target_result_tree(value: object, *, depth: int = 0) -> int:
    """Validate one research tree and bound canonical bytes before encoding it.

    Return the exact canonical byte count, permitting the caller to reuse this
    traversal. Shared in-memory subtrees count in full without being expanded.
    """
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


def target_execution_context(
    *,
    authority: object,
    target_ref: str,
    graph_ref: str,
    target_spec_hash: str,
    workspace_directory: Path | str | None = None,
    frozen_input_manifest_path: str | None = None,
) -> dict[str, object]:
    """Project an already issuer-verified authority, rejecting mismatched scope."""
    # These imports happen after Owner composition, keeping the limit definitions
    # at their actual intake boundaries without a module import cycle.
    from meta_research.target_run_finalizer import (
        TARGET_ROOT_MAX_RESULT_DOCUMENT_BYTES,
    )
    if (authority is None or getattr(authority, "target_ref", None) != target_ref
            or getattr(authority, "graph_ref", None) != graph_ref
            or getattr(authority, "target_spec_hash", None) != target_spec_hash):
        raise OwnerConflict("target_measurement_domain_authority_invalid")
    protocol = authority.measurement_contract.protocol_version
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
                "形成草稿后，可从本 Target 工作目录按此 argv 检查草稿中填写的 schema_ref 和正式评价指标键。"
                "使用当前冻结参数，按返回的字段与草稿摘要定位所需修正。"
                "有确定冲突时修正对应声明并保留已有工作。正式接纳仍由 Owner 在结束后核验。"
            ),
        },
        "authority_hash": authority.authority_hash,
        "target_spec_hash": authority.target_spec_hash,
        "measurement_contract": measurement_contract_to_dict(authority.measurement_contract),
        "artifact_limits": {
            "artifact_bytes": None,
            "artifact_set_bytes": None,
            "result_document_bytes": TARGET_ROOT_MAX_RESULT_DOCUMENT_BYTES,
            "result_canonical_bytes": TARGET_ROOT_MAX_RESULT_DOCUMENT_BYTES,
            "scientific_tree_depth": TARGET_METRIC_MAX_DEPTH,
            "storage": "RM streams selected files and directory trees into managed storage; available disk space and actual I/O govern large data and checkpoints.",
            "supported_entries": "regular files and directories, no links",
        },
        "result_encoding": "UTF-8 JSON; source bytes retained, semantic hash normalized; JSON integers retain their exact integer type and value, with no fixed 53/63-bit scientific magnitude limit",
        "result_schema_policy": "Initial result_schema guides structure; evolved domain fields and types are allowed. Protocol metric keys, exact identities, provenance, valid JSON and finite numeric safety remain binding.",
    }


def target_execution_skill_text() -> str:
    """Point the business turn at the role method maintained by the Harness."""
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
        "usage": "Use this absolute project Python entry without relying on PATH. The manifest command follows inputs/manifest.json and verifies the frozen manifest hash before returning its original bytes. Pass argv as separate arguments; shell use requires quoting each argument for that shell. Other research environments must be selected from the accepted Environment bindings.",
    }


def target_execution_reading_prompt(prompt: str, workspace_directory: Path) -> str:
    if not (workspace_directory / "inputs" / "manifest.json").is_file():
        return prompt
    from meta_research.owners.common import canonical_json
    return "Execution reading tools:\n" + canonical_json(target_execution_reading_tools(workspace_directory)) + "\n" + prompt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a Target result draft against its frozen metric keys and result schema identity.")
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
    if (
        not isinstance(protocol, dict)
        or set(protocol).difference({"result_schema_ref", "evaluation_ref"})
        != {"protocol_version_ref", "required_metric_keys", "optional_metric_keys"}
        or ("result_schema_ref" in protocol and
            (not isinstance(protocol["result_schema_ref"], str) or not protocol["result_schema_ref"]))
        or ("evaluation_ref" in protocol and
            (not isinstance(protocol["evaluation_ref"], str) or not protocol["evaluation_ref"]))
        or not isinstance(protocol["protocol_version_ref"], str)
        or not protocol["protocol_version_ref"]
        or any(
            not isinstance(protocol[key], list)
            or any(not isinstance(name, str) or not name for name in protocol[key])
            for key in ("required_metric_keys", "optional_metric_keys")
        )
    ):
        parser.error("--check-result needs the exact ProtocolVersion ref, its two key lists, and valid optional result_schema_ref/evaluation_ref")

    from meta_research.target_run_finalizer import (
        decode_result_json_bytes,
        read_reserved_target_result_draft_bytes,
    )

    details: dict[str, object] = {"protocol_version_ref": protocol.pop("protocol_version_ref")}
    expected_schema = protocol.pop("result_schema_ref", None)
    expected_evaluation_ref = protocol.pop("evaluation_ref", None)
    try:
        raw, raw_sha256 = read_reserved_target_result_draft_bytes(Path.cwd())
        details["draft_sha256"] = raw_sha256
    except OwnerConflict as error:
        details.update(status="draft_unreadable", code=error.code)
        if feedback := getattr(error, "feedback", None):
            details["feedback"] = feedback
        print(canonical_json(details))
        return 2

    try:
        parsed_value = decode_result_json_bytes(raw)
    except OwnerConflict as error:
        details.update(status="declaration_invalid", code=error.code)
        if feedback := getattr(error, "feedback", None):
            details["feedback"] = feedback
        print(canonical_json(details))
        return 1

    validation = validate_target_result_draft_core(
        parsed_value,
        expected_schema=expected_schema,
        check_assessment_evidence=True,
        workspace_root=Path.cwd(),
        expected_evaluation_ref=expected_evaluation_ref,
        required_metric_keys=protocol["required_metric_keys"],
        optional_metric_keys=protocol["optional_metric_keys"],
        check_metrics_against_protocol=True,
    )
    exit_code = 0
    if validation.issues:
        primary = validation.issues[0]
        feedback = "\n".join(f"{item.path}: {item.detail}" for item in validation.issues)
        details.update(
            status="declaration_invalid",
            code=primary.code,
            path=primary.path,
            feedback=feedback[:4096],
        )
        exit_code = 1
    elif validation.metric_failures:
        failures = list(validation.metric_failures)
        key_failures = [
            item for item in failures
            if item["missing_metric_keys"] or item["unexpected_metric_keys"]
        ]
        chosen_status = "metric_key_mismatch" if key_failures else "metric_value_invalid"
        primary_fail = key_failures[0] if key_failures else failures[0]
        details.update(
            status=chosen_status,
            run_key=primary_fail["run_key"],
            attempt_key=primary_fail["attempt_key"],
            missing_metric_keys=primary_fail["missing_metric_keys"],
            unexpected_metric_keys=primary_fail["unexpected_metric_keys"],
        )
        if primary_fail.get("invalid_metric_values"):
            details["invalid_metric_values"] = primary_fail["invalid_metric_values"]
        if len(validation.work) > 1 or len(failures) > 1:
            details["failing_evaluations"] = failures
        exit_code = 1
    elif validation.copied_identity_mismatch is not None:
        pass
    elif validation.external_protocol_evaluations:
        details.update(
            status="requires_owner_verification",
            reason="unverified_external_protocol",
            unverified_external_protocol=list(validation.external_protocol_evaluations),
        )
        exit_code = 2
    elif validation.is_semantic_barrier:
        details.update(status="semantic_barrier")
    elif validation.run_only:
        details.update(
            status="no_completed_assessment",
            run_key=validation.primary_run_key,
            attempt_key=validation.primary_attempt_key,
            missing_metric_keys=[],
            unexpected_metric_keys=[],
        )
    else:
        details.update(
            status="keys_match",
            run_key=validation.primary_run_key,
            attempt_key=validation.primary_attempt_key,
            missing_metric_keys=[],
            unexpected_metric_keys=[],
        )

    if validation.copied_identity_mismatch is not None:
        details.update(validation.copied_identity_mismatch)
        exit_code = 1

    print(canonical_json(details))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
