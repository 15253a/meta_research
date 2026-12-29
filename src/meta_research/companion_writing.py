"""Writing is an ordinary Companion request, anchored to a lightweight T0 snapshot."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path, PurePosixPath
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text

from meta_research.owners.common import (
    OwnerConflict,
    is_safe_workspace_dirname,
    new_ref,
)


class WritingMaterial(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version_ref: str = Field(min_length=1, max_length=128)
    content_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    role: Literal["source", "draft", "feedback", "document_template", "presentation_template", "dependency"]


class ContentModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["current", "configured_api", "task_api"] = "current"
    config_ref: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    endpoint: str | None = Field(default=None, max_length=2048)
    model: str | None = Field(default=None, min_length=1, max_length=256)
    protocol: Literal["openai_chat_completions", "openai_responses", "anthropic_messages"] | None = None
    api_key_ref: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    instructions: str | None = Field(default=None, max_length=12000)

    @model_validator(mode="after")
    def configuration(self):
        if (self.kind == "configured_api") != (self.config_ref is not None):
            raise ValueError("content_model_configuration_required")
        fields = (self.endpoint, self.model, self.protocol, self.api_key_ref)
        if self.kind == "task_api":
            if any(value is None for value in fields):
                raise ValueError("content_model_task_configuration_required")
            validate_content_endpoint(self.endpoint)
            if not self.model.strip():
                raise ValueError("content_model_task_configuration_required")
        elif any(value is not None for value in (*fields, self.instructions)):
            raise ValueError("content_model_configuration_ambiguous")
        return self


def validate_content_endpoint(endpoint: str) -> None:
    parsed = urlsplit(endpoint)
    if (parsed.scheme not in {"https", "http"} or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or any(char.isspace() or ord(char) < 32 for char in endpoint)):
        raise ValueError("content_model_endpoint_invalid")
    try:
        parsed.port
    except ValueError:
        raise ValueError("content_model_endpoint_invalid") from None


class WritingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_type: Literal["report", "paper", "presentation"] = "report"
    include_presentation: bool = False
    task_scope: Literal["full_document", "outline", "revision"] = "full_document"
    requirements: str = Field(min_length=1, max_length=12000)
    materials: list[WritingMaterial] = Field(default_factory=list, max_length=100)
    model: ContentModel = Field(default_factory=ContentModel)
    output_directory: str | None = Field(default=None, max_length=512)

    @model_validator(mode="after")
    def relative_output(self):
        if self.output_directory is not None:
            path = PurePosixPath(self.output_directory)
            if (not self.output_directory or path.is_absolute() or ".." in path.parts
                    or "\\" in self.output_directory or ":" in self.output_directory
                    or any(part.startswith(".") for part in path.parts)):
                raise ValueError("writing_output_directory_invalid")
        return self


@dataclass(frozen=True)
class PreparedWritingSnapshot:
    snapshot_ref: str
    quest_ref: str
    observed_at: str
    goal_revision_ref: str | None
    availability: str
    manifest: dict[str, object]
    protected_asset_refs: tuple[str, ...]
    protected_paths: tuple[str, ...]
    removed_locked_materials: tuple[dict[str, object], ...] = ()


def default_writing_output_directory(document_type: str, session_ref: str | None = None) -> str:
    if not session_ref:
        return "deliverables"
    suffix = session_ref.rsplit("_", 1)[-1][:12]
    safe_type = document_type if document_type in {"report", "paper", "presentation"} else "writing"
    return f"deliverables/{safe_type}-{suffix}"


def _normalize_observed_at(value: object) -> str:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat().replace("+00:00", "Z")
    return datetime.now(tz=timezone.utc).isoformat().replace("+00:00", "Z")


def sanitize_writing_config(
    request: WritingRequest,
    *,
    output_directory: str,
    basis_observed_at: str | float | None = None,
    snapshot_ref: str | None = None,
) -> dict[str, object]:
    """Return non-secret, zero-64-hex session-level Writing metadata for UI & recovery."""
    config: dict[str, object] = {
        "document_type": request.document_type,
        "include_presentation": bool(request.include_presentation),
        "task_scope": request.task_scope,
        "output_directory": output_directory,
        "model": request.model.model_dump(exclude_none=True),
        "materials": [
            {"version_ref": item.version_ref, "role": item.role}
            for item in request.materials
        ],
    }
    if basis_observed_at is not None:
        config["basis_observed_at"] = _normalize_observed_at(basis_observed_at)
    if snapshot_ref:
        config["snapshot_ref"] = str(snapshot_ref)
    return config


def _asset_belongs_to_any_other_quest(connection, *, asset_ref: str, version_ref: str, quest_ref: str) -> bool:
    """Return True when an asset family or version is bound to another Quest (not unattached)."""
    other_role = connection.execute(
        text(
            "SELECT 1 FROM rg_asset_roles "
            "WHERE (version_ref = :version_ref OR asset_ref = :asset_ref) "
            "AND quest_ref != :quest_ref LIMIT 1"
        ),
        {"version_ref": version_ref, "asset_ref": asset_ref, "quest_ref": quest_ref},
    ).first()
    if other_role is not None:
        return True
    changes = connection.execute(
        text(
            "SELECT payload_json FROM rm_asset_changes "
            "WHERE asset_ref = :asset_ref AND kind = 'initial'"
        ),
        {"asset_ref": asset_ref},
    ).scalars().all()
    for raw in changes:
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            continue
        origin = payload.get("origin_quest_ref") if isinstance(payload, dict) else None
        if isinstance(origin, str) and origin and origin != quest_ref:
            return True
    other_manifest = connection.execute(
        text(
            "SELECT 1 FROM rm_target_root_completion_manifests m "
            "JOIN ar_target_launches l ON l.target_ref = m.target_ref "
            "WHERE l.quest_ref != :quest_ref "
            "AND EXISTS (SELECT 1 FROM json_tree(m.entries_json) j "
            "            WHERE j.key IN ('version_ref','asset_version_ref') AND j.value = :version_ref) "
            "LIMIT 1"
        ),
        {"quest_ref": quest_ref, "version_ref": version_ref},
    ).first()
    return other_manifest is not None


def _hidden_work_material_paths(connection, quest_ref: str) -> tuple[Path, ...]:
    """Return resolved paths of human-hidden (`visible_to_agents = 0`) work materials in `quest_ref`."""
    from meta_research.work_materials import quest_material_aliases

    hidden: list[Path] = []
    for entry in quest_material_aliases(connection, quest_ref, visible_only=False):
        sel = entry.selection if isinstance(entry.selection, dict) else {}
        abs_path = sel.get("absolute_path")
        if entry.ready and not entry.visible_to_agents and isinstance(abs_path, str) and abs_path:
            try:
                hidden.append(Path(abs_path).resolve(strict=False))
            except OSError:
                hidden.append(Path(abs_path))
    return tuple(hidden)


def _path_is_hidden(locator: str, hidden_paths: tuple[Path, ...]) -> bool:
    if not hidden_paths or not locator:
        return False
    try:
        candidate = Path(locator).resolve(strict=False)
    except OSError:
        candidate = Path(locator)
    for hidden in hidden_paths:
        if candidate == hidden or hidden in candidate.parents:
            return True
    return False


def _asset_custody_info(connection, version_ref: str) -> tuple[str, str | None]:
    row = connection.execute(
        text(
            "SELECT custody_mode, source_locator FROM rm_asset_custodies "
            "WHERE version_ref = :version_ref LIMIT 1"
        ),
        {"version_ref": version_ref},
    ).first()
    if row is None:
        return "managed", None
    mode = str(row.custody_mode or "managed")
    locator = str(row.source_locator) if isinstance(row.source_locator, str) and row.source_locator else None
    return mode, locator


def is_linked_local_asset_hidden_in_quest(
    connection, *, quest_ref: str, version_ref: str
) -> bool:
    """Return True when `version_ref` is a `linked_local` asset pointing at a hidden Quest work material."""
    if not quest_ref or not version_ref:
        return False
    custody_mode, source_locator = _asset_custody_info(connection, version_ref)
    if custody_mode != "linked_local" or not source_locator:
        return False
    hidden_paths = _hidden_work_material_paths(connection, quest_ref)
    return _path_is_hidden(source_locator, hidden_paths)


def validate_and_resolve_writing_materials(
    materials: list[WritingMaterial] | tuple[WritingMaterial, ...],
    *,
    quest_ref: str | None,
    memory,
    research_graph=None,
    database=None,
    skip_unavailable: bool = False,
) -> tuple[list[dict[str, object]], list[str], list[str], list[dict[str, object]]]:
    """Resolve locked writing materials into zero-copy read-only pointers without copying files.

    Returns ``(locked_materials, protected_asset_refs, protected_paths, removed_materials)``.
    Enforces single-Quest scope (blocking assets owned by other Quests while permitting
    user-uploaded unattached standalone templates) and ``visible_to_agents = 1`` for
    ``linked_local`` paths matching hidden Quest work materials.
    """
    locked_materials: list[dict[str, object]] = []
    protected_asset_refs: list[str] = []
    protected_paths: list[str] = []
    removed_materials: list[dict[str, object]] = []
    seen_versions: set[str] = set()

    if not materials:
        return locked_materials, protected_asset_refs, protected_paths, removed_materials

    hidden_paths: tuple[Path, ...] = ()
    if database is not None and quest_ref:
        with database.read() as conn:
            hidden_paths = _hidden_work_material_paths(conn, quest_ref)

    for selected in materials:
        asset = memory.query_asset_version(selected.version_ref) if memory is not None else None
        if asset is None or (
            selected.content_hash is not None and asset.content_hash != selected.content_hash
        ):
            if skip_unavailable:
                removed_materials.append({
                    "version_ref": selected.version_ref,
                    "role": selected.role,
                    "reason": "writing_material_version_unavailable",
                })
                continue
            raise OwnerConflict("writing_material_version_unavailable")
        memory.verify_asset_binding(
            asset_ref=asset.asset_ref,
            version_ref=asset.version_ref,
            content_hash=asset.content_hash,
            manifest_hash=asset.manifest_hash,
            receipt=asset.receipt,
        )

        # Single-Quest scope enforcement: allow Quest-owned assets and standalone unattached
        # templates uploaded by the user; strictly block assets belonging to another Quest.
        if research_graph is not None and quest_ref:
            in_quest = False
            try:
                research_graph.verify_asset_quest_scope(
                    asset.version_ref,
                    quest_ref=quest_ref,
                    allow_terminal_diagnostics=True,
                )
                in_quest = True
            except OwnerConflict:
                in_quest = False
            if not in_quest and database is not None:
                with database.read() as conn:
                    belongs_elsewhere = _asset_belongs_to_any_other_quest(
                        conn,
                        asset_ref=asset.asset_ref,
                        version_ref=asset.version_ref,
                        quest_ref=quest_ref,
                    )
                if belongs_elsewhere:
                    if skip_unavailable:
                        removed_materials.append({
                            "version_ref": asset.version_ref,
                            "role": selected.role,
                            "reason": "writing_material_quest_scope_invalid",
                        })
                        continue
                    raise OwnerConflict("writing_material_quest_scope_invalid")

        custody_mode = "managed"
        source_locator: str | None = None
        if database is not None:
            with database.read() as conn:
                custody_mode, source_locator = _asset_custody_info(conn, asset.version_ref)

        if custody_mode == "linked_local" and source_locator and _path_is_hidden(source_locator, hidden_paths):
            if skip_unavailable:
                removed_materials.append({
                    "version_ref": asset.version_ref,
                    "role": selected.role,
                    "reason": "writing_material_hidden",
                })
                continue
            raise OwnerConflict("writing_material_hidden")

        display_name = getattr(asset, "display_name", None) or asset.version_ref
        locked_materials.append({
            "version_ref": asset.version_ref,
            "asset_ref": asset.asset_ref,
            "role": selected.role,
            "display_name": str(display_name),
            "media_type": asset.media_type,
            "custody": custody_mode,
            "reader": {
                "operation_id": "research_memory.content.read",
                "arguments": {
                    "source_ref": asset.version_ref,
                    "version_ref": asset.version_ref,
                },
            },
        })
        if asset.version_ref not in seen_versions:
            seen_versions.add(asset.version_ref)
            protected_asset_refs.append(asset.version_ref)
        if custody_mode == "linked_local" and source_locator and Path(source_locator).is_absolute():
            if source_locator not in protected_paths:
                protected_paths.append(source_locator)

    return locked_materials, protected_asset_refs, protected_paths, removed_materials


def _t0_window_workspace_paths(
    connection,
    *,
    quest_ref: str,
    target_workspace_root: Path | None,
    root_workspaces=None,
) -> list[str]:
    """Collect bounded T0-window (<= 3 recent cycles) workspace paths for active GC protection."""
    from meta_research.owners.advancement_engine import recent_workspace_cycles

    paths: list[str] = []
    seen: set[str] = set()
    try:
        window = recent_workspace_cycles(connection, quest_ref)
    except OwnerConflict:
        window = ()
    if not window:
        return paths

    placeholders = ", ".join(f":c{i}" for i in range(len(window)))
    params = {f"c{i}": cycle_ref for i, cycle_ref in enumerate(window)}
    params["quest"] = quest_ref

    if target_workspace_root is not None:
        rows = connection.execute(
            text(
                "SELECT DISTINCT w.root_name "
                "FROM ar_target_run_workspaces w "
                "JOIN ar_target_launches a USING(target_ref) "
                "JOIN ae_stage_run_requests r ON r.request_ref = a.stage_request_ref "
                f"WHERE a.quest_ref = :quest AND r.cycle_ref IN ({placeholders})"
            ),
            params,
        ).scalars().all()
        for root_name in rows:
            if isinstance(root_name, str) and is_safe_workspace_dirname(root_name):
                candidate = str((Path(target_workspace_root) / root_name).resolve(strict=False))
                if candidate not in seen:
                    seen.add(candidate)
                    paths.append(candidate)

    if root_workspaces is not None:
        stage_rows = connection.execute(
            text(
                "SELECT s.run_ref, s.cycle_ref, s.stage "
                "FROM ar_stage_runs s "
                "JOIN ae_cycles c USING(cycle_ref) "
                f"WHERE c.quest_ref = :quest AND s.cycle_ref IN ({placeholders})"
            ),
            params,
        ).all()
        for row in stage_rows:
            try:
                loc = root_workspaces.read_stage_workspace_location(
                    row.run_ref, row.cycle_ref, row.stage
                )
                candidate = str(Path(loc.directory).resolve(strict=False))
            except Exception:
                continue
            if candidate not in seen:
                seen.add(candidate)
                paths.append(candidate)

    return paths


def build_t0_writing_snapshot(
    *,
    quest_ref: str,
    science: dict[str, object] | None,
    locked_materials: list[dict[str, object]],
    protected_asset_refs: list[str],
    protected_paths: list[str],
    database,
    target_workspace_root: Path | None = None,
    root_workspaces=None,
    snapshot_ref: str | None = None,
    removed_locked_materials: list[dict[str, object]] | tuple[dict[str, object], ...] = (),
) -> PreparedWritingSnapshot:
    """Build a lightweight T0 pointer manifest reusing the single-WAL `writing_context` cut."""
    from meta_research.work_materials import quest_material_aliases

    snap_ref = snapshot_ref or new_ref("wsnap")
    sci = science if isinstance(science, dict) else {}
    observed_at = _normalize_observed_at(sci.get("basis_observed_at"))
    goal_revision_ref = (
        str(sci["goal_revision_ref"])
        if isinstance(sci.get("goal_revision_ref"), str) and sci["goal_revision_ref"]
        else None
    )
    question_ref = (
        str(sci["question_ref"])
        if isinstance(sci.get("question_ref"), str) and sci["question_ref"]
        else None
    )
    availability = (
        str(sci["availability"])
        if isinstance(sci.get("availability"), str) and sci["availability"]
        else "no_accepted_scientific_result"
    )
    questions_dir: list[dict[str, object]] = []
    for q in sci.get("questions") or ():
        if not isinstance(q, dict) or not isinstance(q.get("question_ref"), str):
            continue
        cycles_dir: list[dict[str, object]] = []
        for c in q.get("cycles") or ():
            if not isinstance(c, dict) or not isinstance(c.get("cycle_ref"), str):
                continue
            cycles_dir.append({
                "cycle_ref": c["cycle_ref"],
                "round": c.get("round"),
                "current_stage": c.get("current_stage"),
                "stages_accepted": list(c.get("stages_accepted") or ()),
                "target_count": int(c.get("target_count") or 0),
                "cycle_reader": c.get("cycle_reader"),
            })
        questions_dir.append({
            "question_ref": q["question_ref"],
            "lifecycle_status": q.get("lifecycle_status"),
            "lifecycle_revision": q.get("lifecycle_revision"),
            "reader": q.get("reader"),
            "history_reader": q.get("history_reader"),
            "cycles": cycles_dir,
        })

    visible_work_materials: list[dict[str, object]] = []
    all_protected_paths: list[str] = list(dict.fromkeys(protected_paths))

    if database is not None:
        with database.read_snapshot() as conn:
            for alias in quest_material_aliases(conn, quest_ref, visible_only=True):
                sel = alias.selection if isinstance(alias.selection, dict) else {}
                abs_path = sel.get("absolute_path")
                kind = str(sel.get("kind") or "file")
                display_name = (
                    sel.get("label")
                    or sel.get("display_name")
                    or (Path(abs_path).name if isinstance(abs_path, str) and abs_path else alias.material_key)
                )
                visible_work_materials.append({
                    "reference_ref": alias.material_key,
                    "display_name": str(display_name),
                    "kind": kind,
                    "reader": {
                        "operation_id": "human_interaction.read",
                        "arguments": {
                            "entry_kind": "materials",
                            "reference_ref": alias.material_key,
                        },
                    },
                })
                if isinstance(abs_path, str) and abs_path and Path(abs_path).is_absolute():
                    if abs_path not in all_protected_paths:
                        all_protected_paths.append(abs_path)

            for ws_path in _t0_window_workspace_paths(
                conn,
                quest_ref=quest_ref,
                target_workspace_root=target_workspace_root,
                root_workspaces=root_workspaces,
            ):
                if ws_path not in all_protected_paths:
                    all_protected_paths.append(ws_path)

    research_notes_reader = sci.get("research_notes_reader") or {
        "operation_id": "research_memory.research_notes.read",
        "arguments": {"source": "research_notes"},
    }
    manifest: dict[str, object] = {
        "snapshot_ref": snap_ref,
        "observed_at": observed_at,
        "quest_ref": quest_ref,
        "question_ref": question_ref,
        "goal_revision_ref": goal_revision_ref,
        "availability": availability,
        "questions": questions_dir,
        "locked_materials": list(locked_materials),
        "visible_work_materials": visible_work_materials,
        "research_notes_reader": research_notes_reader,
    }
    return PreparedWritingSnapshot(
        snapshot_ref=snap_ref,
        quest_ref=quest_ref,
        observed_at=observed_at,
        goal_revision_ref=goal_revision_ref,
        availability=availability,
        manifest=manifest,
        protected_asset_refs=tuple(protected_asset_refs),
        protected_paths=tuple(all_protected_paths),
        removed_locked_materials=tuple(removed_locked_materials),
    )


def summarize_writing_snapshot(
    manifest: dict[str, object] | None,
    *,
    has_pending_refresh: bool = False,
) -> dict[str, object] | None:
    """Project a compact zero-64-hex UI/API summary from a persisted T0 snapshot manifest."""
    if not isinstance(manifest, dict) or not isinstance(manifest.get("snapshot_ref"), str):
        return None
    questions = manifest.get("questions") if isinstance(manifest.get("questions"), list) else []
    locked = manifest.get("locked_materials") if isinstance(manifest.get("locked_materials"), list) else []
    visible_mats = (
        manifest.get("visible_work_materials")
        if isinstance(manifest.get("visible_work_materials"), list)
        else []
    )
    cycle_count = 0
    for q in questions:
        if isinstance(q, dict) and isinstance(q.get("cycles"), list):
            cycle_count += len(q["cycles"])
    return {
        "snapshot_ref": str(manifest["snapshot_ref"]),
        "observed_at": str(manifest.get("observed_at") or ""),
        "quest_ref": str(manifest.get("quest_ref") or ""),
        "question_ref": manifest.get("question_ref"),
        "goal_revision_ref": manifest.get("goal_revision_ref"),
        "availability": str(manifest.get("availability") or "no_accepted_scientific_result"),
        "question_count": len(questions),
        "cycle_count": cycle_count,
        "locked_materials_count": len(locked),
        "locked_materials": [
            {
                "version_ref": str(item.get("version_ref") or ""),
                "asset_ref": item.get("asset_ref"),
                "role": str(item.get("role") or "source"),
                "display_name": str(item.get("display_name") or item.get("version_ref") or ""),
                "media_type": item.get("media_type"),
                "custody": item.get("custody"),
            }
            for item in locked
            if isinstance(item, dict) and item.get("version_ref")
        ],
        "visible_work_materials_count": len(visible_mats),
        "has_pending_refresh": bool(has_pending_refresh),
    }


def diff_writing_snapshots(
    previous_manifest: dict[str, object] | None,
    current_manifest: dict[str, object],
    *,
    removed_locked_materials: list[dict[str, object]] | tuple[dict[str, object], ...] = (),
) -> dict[str, object]:
    """Compute a deterministic, concise, purely objective diff between two T0 snapshot manifests.

    Never fabricates scientific judgment and never dumps whole stage bodies.
    """
    prev = previous_manifest if isinstance(previous_manifest, dict) else {}
    prev_goal = prev.get("goal_revision_ref")
    curr_goal = current_manifest.get("goal_revision_ref")
    goal_changed = prev_goal != curr_goal

    prev_questions: dict[str, dict[str, object]] = {
        str(q["question_ref"]): q
        for q in (prev.get("questions") or ())
        if isinstance(q, dict) and isinstance(q.get("question_ref"), str)
    }
    prev_cycles: dict[tuple[str, str], dict[str, object]] = {}
    for q_ref, q in prev_questions.items():
        for c in q.get("cycles") or ():
            if isinstance(c, dict) and isinstance(c.get("cycle_ref"), str):
                prev_cycles[(q_ref, str(c["cycle_ref"]))] = c

    added_questions: list[dict[str, object]] = []
    updated_questions: list[dict[str, object]] = []
    added_cycles: list[dict[str, object]] = []
    updated_cycles: list[dict[str, object]] = []

    for q in current_manifest.get("questions") or ():
        if not isinstance(q, dict) or not isinstance(q.get("question_ref"), str):
            continue
        q_ref = str(q["question_ref"])
        q_pointer = {
            "question_ref": q_ref,
            "lifecycle_status": q.get("lifecycle_status"),
            "lifecycle_revision": q.get("lifecycle_revision"),
            "reader": q.get("reader"),
            "history_reader": q.get("history_reader"),
        }
        old_q = prev_questions.get(q_ref)
        if old_q is None:
            added_questions.append(q_pointer)
        elif (
            old_q.get("lifecycle_status") != q.get("lifecycle_status")
            or old_q.get("lifecycle_revision") != q.get("lifecycle_revision")
        ):
            updated_questions.append(q_pointer)

        for c in q.get("cycles") or ():
            if not isinstance(c, dict) or not isinstance(c.get("cycle_ref"), str):
                continue
            c_ref = str(c["cycle_ref"])
            c_pointer = {
                "question_ref": q_ref,
                "cycle_ref": c_ref,
                "round": c.get("round"),
                "current_stage": c.get("current_stage"),
                "stages_accepted": list(c.get("stages_accepted") or ()),
                "target_count": int(c.get("target_count") or 0),
                "cycle_reader": c.get("cycle_reader"),
            }
            old_c = prev_cycles.get((q_ref, c_ref))
            if old_c is None:
                added_cycles.append(c_pointer)
            elif (
                old_c.get("current_stage") != c.get("current_stage")
                or list(old_c.get("stages_accepted") or ()) != c_pointer["stages_accepted"]
                or int(old_c.get("target_count") or 0) != c_pointer["target_count"]
            ):
                updated_cycles.append(c_pointer)

    prev_mats = {
        str(m["reference_ref"]): m
        for m in (prev.get("visible_work_materials") or ())
        if isinstance(m, dict) and isinstance(m.get("reference_ref"), str)
    }
    curr_mats = {
        str(m["reference_ref"]): m
        for m in (current_manifest.get("visible_work_materials") or ())
        if isinstance(m, dict) and isinstance(m.get("reference_ref"), str)
    }
    added_visible_work_materials = [
        curr_mats[k] for k in sorted(curr_mats) if k not in prev_mats
    ]
    removed_visible_work_materials = [
        {
            "reference_ref": k,
            "display_name": prev_mats[k].get("display_name"),
        }
        for k in sorted(prev_mats)
        if k not in curr_mats
    ]

    removed_locked = list(removed_locked_materials)
    prev_locked_refs = {
        (str(m.get("version_ref") or ""), str(m.get("role") or ""))
        for m in (prev.get("locked_materials") or ())
        if isinstance(m, dict) and m.get("version_ref")
    }
    curr_locked_refs = {
        (str(m.get("version_ref") or ""), str(m.get("role") or ""))
        for m in (current_manifest.get("locked_materials") or ())
        if isinstance(m, dict) and m.get("version_ref")
    }
    locked_materials_unchanged = (prev_locked_refs == curr_locked_refs) and not removed_locked

    has_changes = bool(
        goal_changed
        or added_questions
        or updated_questions
        or added_cycles
        or updated_cycles
        or added_visible_work_materials
        or removed_visible_work_materials
        or not locked_materials_unchanged
    )
    return {
        "previous_snapshot_ref": prev.get("snapshot_ref"),
        "snapshot_ref": current_manifest.get("snapshot_ref"),
        "previous_observed_at": prev.get("observed_at"),
        "observed_at": current_manifest.get("observed_at"),
        "goal_changed": goal_changed,
        "previous_goal_revision_ref": prev_goal,
        "goal_revision_ref": curr_goal,
        "added_questions": added_questions,
        "updated_questions": updated_questions,
        "added_cycles": added_cycles,
        "updated_cycles": updated_cycles,
        "added_visible_work_materials": added_visible_work_materials,
        "removed_visible_work_materials": removed_visible_work_materials,
        "locked_materials_unchanged": locked_materials_unchanged,
        "removed_locked_materials": removed_locked,
        "has_changes": has_changes,
        "research_notes_reader": current_manifest.get("research_notes_reader"),
    }


def writing_message(
    request: WritingRequest,
    message: str,
    memory,
    *,
    science=None,
    workspace_root: Path | None = None,
    input_key: str | None = None,
    session_ref: str | None = None,
    default_output_directory: str = "deliverables",
    locked_materials: list[dict[str, object]] | None = None,
    writing_snapshot: dict[str, object] | None = None,
    quest_ref: str | None = None,
    research_graph=None,
    database=None,
) -> str:
    del workspace_root, input_key, session_ref
    if locked_materials is None:
        resolved_materials, _, _, _ = validate_and_resolve_writing_materials(
            request.materials,
            quest_ref=quest_ref,
            memory=memory,
            research_graph=research_graph,
            database=database,
        )
    else:
        resolved_materials = list(locked_materials)
    task = request.model_dump()
    task["model"] = request.model.model_dump(exclude_none=True)
    task["materials"] = resolved_materials
    if writing_snapshot is not None:
        task["writing_snapshot"] = writing_snapshot
    task["scientific_context"] = science
    task["output_directory"] = request.output_directory or default_output_directory
    return (
        message
        + "\n\n写作任务（普通助手会话）：\n"
        + json.dumps(task, ensure_ascii=False, sort_keys=True)
        + "\n使用共用 writing-report/SKILL.md 与 references/context-and-handoff.md。"
        "本会话绑定轻量 T0 研究快照（writing_snapshot），手选锁定材料不再预拷贝到工作区，请按需调用各自 reader（research_memory.content.read）只读取用；"
        "成稿与修改保存到 output_directory。"
        "未收到人类手动刷新快照的基准变化摘要前，以 T0 快照观测时刻作为稳定研究基准，从全部获授权材料自主取材，交付到人为止，不向 Cycle 派工。"
        "model.kind 为 current 时由当前助手写作；为 configured_api 或 task_api 时调用 "
        "assistant.content.generate（仅传 messages:[{role,content}]，失败如实报告，不改用当前模型代写），"
        "返回文本仍须由助手核对、排版并交付文件。"
    )
