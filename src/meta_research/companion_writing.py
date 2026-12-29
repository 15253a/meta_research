"""Writing is an ordinary Companion request, with exact selected inputs."""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.accepted_materials import selected_material_path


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


def _selected_material_path(
    memory, asset, workspace_root: Path, input_key: str, *, session_ref: str | None = None
) -> Path:
    return selected_material_path(
        memory,
        asset,
        workspace_root,
        input_key,
        directory="writing-inputs",
        error_prefix="writing_input",
        session_ref=session_ref,
    )


def default_writing_output_directory(document_type: str, session_ref: str | None = None) -> str:
    if not session_ref:
        return "deliverables"
    suffix = session_ref.rsplit("_", 1)[-1][:12]
    safe_type = document_type if document_type in {"report", "paper", "presentation"} else "writing"
    return f"deliverables/{safe_type}-{suffix}"


def sanitize_writing_config(
    request: WritingRequest,
    *,
    output_directory: str,
    basis_observed_at: float | None = None,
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
        config["basis_observed_at"] = float(basis_observed_at)
    return config


def writing_message(request: WritingRequest, message: str, memory, *, science=None,
                    workspace_root: Path | None = None, input_key: str | None = None,
                    session_ref: str | None = None,
                    default_output_directory: str = "deliverables") -> str:
    # This is the same authenticated user's accepted-asset read boundary used
    # by the asset browser. Page selection does not narrow their asset access.
    materials = []
    for selected in request.materials:
        asset = memory.query_asset_version(selected.version_ref)
        if asset is None or (
            selected.content_hash is not None and asset.content_hash != selected.content_hash
        ):
            raise OwnerConflict("writing_material_version_unavailable")
        memory.verify_asset_binding(asset_ref=asset.asset_ref,
            version_ref=asset.version_ref, content_hash=asset.content_hash,
            manifest_hash=asset.manifest_hash, receipt=asset.receipt)
        if workspace_root is None:
            raise OwnerConflict("writing_workspace_unavailable")
        path = _selected_material_path(
            memory,
            asset,
            workspace_root,
            input_key or canonical_hash({"task": request.model_dump(), "message": message}),
            session_ref=session_ref,
        )
        materials.append({
            "version_ref": asset.version_ref,
            "role": selected.role,
            "asset_ref": asset.asset_ref,
            "media_type": asset.media_type,
            "path": str(path),
        })
    task = request.model_dump()
    task["model"] = request.model.model_dump(exclude_none=True)
    task["materials"] = materials
    task["scientific_context"] = science
    task["output_directory"] = request.output_directory or default_output_directory
    return (message + "\n\n写作任务（普通助手会话）：\n"
        + json.dumps(task, ensure_ascii=False, sort_keys=True)
        + "\n使用共用 writing-report/SKILL.md 与 references/context-and-handoff.md。"
          "手选材料 path 仅作只读输入副本，成稿与修改保存到 output_directory，保留 writing-inputs/ 原样。"
          "以 scientific_context.basis_observed_at 作为开始基准，从全部获授权材料自主取材，交付到人为止，不向 Cycle 派工。"
          "model.kind 为 current 时由当前助手写作；为 configured_api 或 task_api 时调用 "
          "assistant.content.generate（仅传 messages:[{role,content}]，失败如实报告，不改用当前模型代写），"
          "返回文本仍须由助手核对、排版并交付文件。")
