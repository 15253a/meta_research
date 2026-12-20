"""Pure shared helpers for single-Turn delivered scope baselines and delta prompts."""

from __future__ import annotations

import json
from typing import Any

from meta_research.owners.common import canonical_json
from meta_research.research_pagination import DEFAULT_LIST_PAGE_LIMIT


DELIVERED_SCOPE_SCHEMA = "meta-research/delivered-scope/v1"
DELIVERED_SCOPE_FILENAME = "delivered-scope.json"
PENDING_DELIVERED_SCOPE_FILENAME = "delivered-scope.pending.json"
MOUNTED_MATERIALS_INLINE_LIMIT = 8
WORK_DIRECTORIES_UPDATE_PREFIX = "工作目录授权更新="
MOUNTED_MATERIALS_UPDATE_PREFIX = "挂载材料授权更新="
MOUNTED_MATERIALS_MARKER = (
    "Mounted server materials (persistent read-only references, directly accessible on host "
    'or via human_interaction.read with entry_kind="materials"): '
)
MOUNTED_MATERIALS_PAGE_MARKER = "Mounted server materials page: "
_WORK_DIRECTORIES_MARKER = "Work directories: "
_INITIAL_DIRECTORIES_PREFIX = "Use native file or shell tools in these work directories. "


def prompt_work_directory(entry: dict[str, object]) -> dict[str, object]:
    """Project one native directory entry onto the slim 4-5 key prompt shape."""
    projected: dict[str, object] = {
        "workspace_ref": entry["workspace_ref"],
        "root_kind": entry["root_kind"],
    }
    if entry.get("target_ref") is not None:
        projected["target_ref"] = entry["target_ref"]
    elif entry.get("cycle_ref") is not None:
        projected["cycle_ref"] = entry["cycle_ref"]
    projected["directory"] = entry["directory"]
    projected["access"] = entry["access"]
    return projected


def build_mounted_materials_page(
    *,
    shown_count: int,
    total_count: int,
    page_offset: int,
    query_revision: str | None,
) -> dict[str, object]:
    arguments: dict[str, object] = {
        "entry_kind": "materials",
        "offset": page_offset,
        "limit": DEFAULT_LIST_PAGE_LIMIT,
    }
    if query_revision:
        arguments["query_revision"] = query_revision
    page: dict[str, object] = {
        "shown_count": shown_count,
        "total_count": total_count,
        "offset": page_offset,
        "limit": DEFAULT_LIST_PAGE_LIMIT,
        "next_offset": page_offset,
        "reader": {
            "operation_id": "human_interaction.read",
            "arguments": arguments,
        },
    }
    if query_revision:
        page["query_revision"] = query_revision
    return page


def build_delivered_scope_snapshot(
    current_scope: dict[str, object],
    *,
    sequence: int | None = None,
    acknowledged_dirty_invocations: tuple[str, ...] | list[str] = (),
) -> dict[str, object]:
    snapshot: dict[str, object] = {
        "schema_ref": DELIVERED_SCOPE_SCHEMA,
        "work_directories": [dict(item) for item in current_scope.get("work_directories", ())],  # type: ignore[arg-type]
        "mounted_materials": [dict(item) for item in current_scope.get("mounted_materials", ())],  # type: ignore[arg-type]
    }
    if sequence is not None:
        snapshot["sequence"] = int(sequence)
    if acknowledged_dirty_invocations:
        snapshot["acknowledged_dirty_invocations"] = sorted(set(acknowledged_dirty_invocations))
    return snapshot


def parse_delivered_scope(raw: object) -> dict[str, object] | None:
    if isinstance(raw, str):
        try:
            decoded = json.loads(raw)
        except (TypeError, ValueError):
            return None
    elif isinstance(raw, dict):
        decoded = raw
    else:
        return None
    if not isinstance(decoded, dict):
        return None
    work_dirs = decoded.get("work_directories")
    mounted = decoded.get("mounted_materials")
    if not isinstance(work_dirs, list) or not isinstance(mounted, list):
        return None
    if any(not isinstance(item, dict) or not isinstance(item.get("workspace_ref"), str) for item in work_dirs):
        return None
    if any(not isinstance(item, dict) or not isinstance(item.get("reference_ref"), str) for item in mounted):
        return None
    result: dict[str, object] = {
        "schema_ref": decoded.get("schema_ref") or DELIVERED_SCOPE_SCHEMA,
        "work_directories": [dict(item) for item in work_dirs],
        "mounted_materials": [dict(item) for item in mounted],
    }
    if isinstance(decoded.get("sequence"), int) and not isinstance(decoded.get("sequence"), bool):
        result["sequence"] = int(decoded["sequence"])
    acked = decoded.get("acknowledged_dirty_invocations")
    if isinstance(acked, list) and all(isinstance(item, str) for item in acked):
        result["acknowledged_dirty_invocations"] = list(acked)
    if isinstance(decoded.get("native_session_ref"), str):
        result["native_session_ref"] = decoded["native_session_ref"]
    if isinstance(decoded.get("invocation_hash"), str):
        result["invocation_hash"] = decoded["invocation_hash"]
    return result


def render_initial_scope_prompt(
    current_scope: dict[str, object],
    *,
    is_cycle: bool = True,
) -> str:
    scope = (
        "For Cycle work, the current and previous two Cycles follow the Quest research sequence; "
        "listed paths are limited to this root's scope. "
        "Stage workspaces (root_kind=idea|plan|bundle|reasoning) hold stage scratch and analysis files; "
        "Target workspaces (root_kind=target) hold formal execution desks (inputs/ frozen read-only, implementation/, outputs/, research-note.md) and are cleaned up after the 3-Cycle window unless retained in RM. "
        if is_cycle
        else "This work follows its own workspace lifecycle, outside the three-Cycle window. "
    )
    directories = list(current_scope.get("work_directories", ()))  # type: ignore[arg-type]
    mounted = list(current_scope.get("mounted_materials", ()))  # type: ignore[arg-type]
    query_revision = current_scope.get("mounted_materials_query_revision")
    qrev = query_revision if isinstance(query_revision, str) and query_revision else None
    prompt = (
        _INITIAL_DIRECTORIES_PREFIX
        + scope
        + "Unlisted paths are not granted and do not imply absent research history; "
        "use authorized exact readers for relevant historical content. "
        "Write only in your own read_write directory; other listed work is read-only. "
        "Do not traverse parent directories, private spools or authority stores. "
        "Presence does not admit a formal asset. "
        + _WORK_DIRECTORIES_MARKER
        + canonical_json(directories)
    )
    if mounted:
        shown = mounted[:MOUNTED_MATERIALS_INLINE_LIMIT]
        prompt += "\n" + MOUNTED_MATERIALS_MARKER + canonical_json(shown)
        if len(mounted) > MOUNTED_MATERIALS_INLINE_LIMIT:
            page = build_mounted_materials_page(
                shown_count=len(shown),
                total_count=len(mounted),
                page_offset=MOUNTED_MATERIALS_INLINE_LIMIT,
                query_revision=qrev,
            )
            prompt += "\n" + MOUNTED_MATERIALS_PAGE_MARKER + canonical_json(page)
    return prompt


def render_continuation_scope_prompt(
    current_scope: dict[str, object],
    *,
    baseline_scope: dict[str, object] | None,
    dirty: bool,
) -> str:
    curr_dirs: list[dict[str, Any]] = list(current_scope.get("work_directories", ()))  # type: ignore[arg-type]
    curr_mounted: list[dict[str, Any]] = list(current_scope.get("mounted_materials", ()))  # type: ignore[arg-type]
    query_revision = current_scope.get("mounted_materials_query_revision")
    qrev = query_revision if isinstance(query_revision, str) and query_revision else None
    lines: list[str] = []

    if dirty or baseline_scope is None:
        lines.append(
            WORK_DIRECTORIES_UPDATE_PREFIX
            + canonical_json({"mode": "replace_all", "directories": curr_dirs})
        )
        shown = curr_mounted[:MOUNTED_MATERIALS_INLINE_LIMIT]
        mat_payload: dict[str, object] = {
            "mode": "replace_all",
            "mounted_materials": shown,
            "total_count": len(curr_mounted),
        }
        if len(curr_mounted) > MOUNTED_MATERIALS_INLINE_LIMIT:
            mat_payload["mounted_materials_page"] = build_mounted_materials_page(
                shown_count=len(shown),
                total_count=len(curr_mounted),
                page_offset=MOUNTED_MATERIALS_INLINE_LIMIT,
                query_revision=qrev,
            )
        lines.append(MOUNTED_MATERIALS_UPDATE_PREFIX + canonical_json(mat_payload))
        return "\n".join(lines)

    prev_dirs: list[dict[str, Any]] = list(baseline_scope.get("work_directories", ()))  # type: ignore[arg-type]
    prev_dirs_by_ref = {str(item["workspace_ref"]): item for item in prev_dirs}
    curr_dirs_by_ref = {str(item["workspace_ref"]): item for item in curr_dirs}
    added_dirs = [item for item in curr_dirs if prev_dirs_by_ref.get(str(item["workspace_ref"])) != item]
    removed_dirs = sorted(ref for ref in prev_dirs_by_ref if ref not in curr_dirs_by_ref)
    if added_dirs or removed_dirs:
        lines.append(
            WORK_DIRECTORIES_UPDATE_PREFIX
            + canonical_json({"mode": "delta", "added": added_dirs, "removed": removed_dirs})
        )

    prev_mounted: list[dict[str, Any]] = list(baseline_scope.get("mounted_materials", ()))  # type: ignore[arg-type]
    prev_mat_by_ref = {str(item["reference_ref"]): item for item in prev_mounted}
    curr_mat_by_ref = {str(item["reference_ref"]): item for item in curr_mounted}
    added_all = [item for item in curr_mounted if prev_mat_by_ref.get(str(item["reference_ref"])) != item]
    removed_refs = sorted(ref for ref in prev_mat_by_ref if ref not in curr_mat_by_ref)
    if added_all or removed_refs:
        added_total = len(added_all)
        shown_added = added_all[:MOUNTED_MATERIALS_INLINE_LIMIT]
        mat_delta: dict[str, object] = {
            "mode": "delta",
            "added": shown_added,
            "added_total": added_total,
            "removed": removed_refs,
        }
        if added_total > MOUNTED_MATERIALS_INLINE_LIMIT:
            index_by_ref = {str(item["reference_ref"]): idx for idx, item in enumerate(curr_mounted)}
            page_offset = index_by_ref[str(added_all[MOUNTED_MATERIALS_INLINE_LIMIT]["reference_ref"])]
            mat_delta["mounted_materials_page"] = build_mounted_materials_page(
                shown_count=len(shown_added),
                total_count=len(curr_mounted),
                page_offset=page_offset,
                query_revision=qrev,
            )
        elif len(curr_mounted) > MOUNTED_MATERIALS_INLINE_LIMIT:
            mat_delta["mounted_materials_page"] = build_mounted_materials_page(
                shown_count=MOUNTED_MATERIALS_INLINE_LIMIT,
                total_count=len(curr_mounted),
                page_offset=MOUNTED_MATERIALS_INLINE_LIMIT,
                query_revision=qrev,
            )
        lines.append(MOUNTED_MATERIALS_UPDATE_PREFIX + canonical_json(mat_delta))

    return "\n".join(lines)


def strip_scope_lines(conditions: str) -> str:
    """Remove work-directory / mounted-material lines so time-condition diff stays clean."""
    if not conditions:
        return ""
    kept: list[str] = []
    for line in conditions.splitlines():
        if (
            line.startswith(_INITIAL_DIRECTORIES_PREFIX)
            or line.startswith(MOUNTED_MATERIALS_MARKER)
            or line.startswith(MOUNTED_MATERIALS_PAGE_MARKER)
            or line.startswith(WORK_DIRECTORIES_UPDATE_PREFIX)
            or line.startswith(MOUNTED_MATERIALS_UPDATE_PREFIX)
            or _WORK_DIRECTORIES_MARKER in line
        ):
            continue
        kept.append(line)
    return "\n".join(kept).strip()
