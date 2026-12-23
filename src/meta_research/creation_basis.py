from __future__ import annotations

import base64
import copy
import hashlib
import json
import logging
import mimetypes
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from sqlalchemy import text

from meta_research.context_presentation import ContextReadError, context_read_page
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.research_pagination import (
    DEFAULT_BYTE_PAGE_LIMIT,
    binary_byte_page,
    canonical_reader,
    decode_utf8_window,
    text_byte_page,
)
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation
from meta_research.resource_preparation import prepared_resource


logger = logging.getLogger(__name__)


UNDERSTANDING_FIELDS = (
    "materials", "key_findings", "gaps_and_conflicts",
)
_UNDERSTANDING_FINDING_BLOCKS = ("key_findings", "gaps_and_conflicts")

_DEFAULT_UNREAD_DESCRIPTION = "未在初步摸底阶段展开读取。"
_DEFAULT_PARTIAL_DESCRIPTION = "初步摸底阶段仅查看了关键片段，其余内容留待正式研究按需读取。"
_DEFAULT_DIR_PARTIAL_DESCRIPTION = "初步摸底阶段仅查看了目录轮廓与关键说明文件，其余文件留待正式研究按需读取。"
_COVERAGE_RANK = {"unread": 0, "partial": 1, "read": 2}
_DRAFT_SELF_CITATION_PREFIXES = ("quest_init_", "manual_creation_", "initialization:")
_DRAFT_SELF_CITATION_EXACT = frozenset({"user_draft", "draft", "brief", "user_brief"})


class CreationValidationError(OwnerConflict):
    """Structured validation error surfacing exact field paths."""

    def __init__(self, code: str, errors: tuple[str, ...] | list[str]) -> None:
        normalized = tuple(str(item) for item in errors if str(item).strip())
        if not normalized:
            normalized = (code,)
        summary = "; ".join(normalized[:8])
        if len(normalized) > 8:
            summary += f"; ... ({len(normalized)} total)"
        super().__init__(
            code,
            details={"validation_errors": list(normalized), "summary": summary},
        )
        self.validation_errors: tuple[str, ...] = normalized

    def __str__(self) -> str:
        return f"{self.code}: {'; '.join(self.validation_errors)}"


def _is_draft_self_citation(token: object) -> bool:
    if not isinstance(token, str):
        return False
    stripped = token.strip()
    return stripped in _DRAFT_SELF_CITATION_EXACT or stripped.startswith(_DRAFT_SELF_CITATION_PREFIXES)


def _normalize_citation_shape(citation: object) -> object:
    if not isinstance(citation, dict):
        return citation
    out = dict(citation)
    if "material_key" in out:
        mat_key = out.pop("material_key")
        if not out.get("witness_ref"):
            out["witness_ref"] = mat_key
    return out


def _schema_validation_errors(
    schema: dict[str, object],
    value: object,
    *,
    prefix: str = "",
) -> list[str]:
    from jsonschema import Draft202012Validator

    validator = Draft202012Validator(schema)
    errors: list[str] = []
    for err in sorted(
        validator.iter_errors(value),
        key=lambda item: ([str(part) for part in item.absolute_path], item.message),
    ):
        path = getattr(err, "json_path", None)
        if not isinstance(path, str) or not path:
            parts: list[str] = []
            for part in err.absolute_path:
                if isinstance(part, int):
                    parts.append(f"[{part}]")
                else:
                    parts.append(f".{part}" if parts else str(part))
            path = "".join(parts) or "$"
        elif path.startswith("$."):
            path = path[2:]
        if prefix:
            full_path = prefix.rstrip(".") if path == "$" else f"{prefix}{path}"
        else:
            full_path = path
        errors.append(f"{full_path}: {err.message}")
    return errors


@dataclass(frozen=True)
class InitializationUnderstandingRequest:
    initialization_id: str
    draft_revision: int
    draft_hash: str
    draft: dict[str, object]
    manifest: dict[str, object]
    job_ref: str
    root_session_ref: str
    companion_native_session_ref: str | None
    creation_context_kind: str = "quest_initialization"
    creation_context_ref: str | None = None
    context_generation: int | None = None
    inputs: object | None = None
    reassessment: dict[str, object] | None = None


@dataclass(frozen=True)
class InitializationUnderstandingResult:
    understanding: dict[str, object]
    companion_native_session_ref: str | None = None
    input_identity: object | None = None
    work: object | None = None
    reassessment: dict[str, object] | None = None


@dataclass(frozen=True)
class FirstQuestionSynthesisRequest:
    initialization_id: str
    draft_revision: int
    draft_hash: str
    draft: dict[str, object]
    job_ref: str
    root_session_ref: str
    companion_native_session_ref: str | None
    basis: dict[str, object]
    context: dict[str, object]
    literature_snapshot: dict[str, object] | None
    creation_context_kind: str = "quest_initialization"
    creation_context_ref: str | None = None
    context_generation: int | None = None


@dataclass(frozen=True)
class FirstQuestionSynthesisResult:
    content: dict[str, str]
    adapter_kind: str
    companion_native_session_ref: str | None
    proposal_fork_native_session_ref: str | None = None
    revision: dict[str, object] | None = None
    input_identity: object | None = None
    work: object | None = None


def empty_manifest() -> dict[str, object]:
    return {"entries": [], "submissions": []}


def empty_understanding() -> dict[str, object]:
    return {"materials": [], "key_findings": [], "gaps_and_conflicts": []}


@prepared_resource
def first_creation_instructions():
    root = Path(__file__).resolve().parent / "skills" / "first_creation"
    names = ("SKILL.md", "references/context-contract.md", "references/source-evidence.md",
             "references/literature-corrections.md")
    paths = {name: str(root / name) for name in names}
    contents = {name: Path(path).read_text(encoding="utf-8") for name, path in paths.items()}
    return {"bundle_hash": canonical_hash(contents), "files": list(names), "paths": paths,
            "instructions": "First creation skill source: " + paths["SKILL.md"]
            + "\nResolve references relative to this source; read the relevant reference before its action.\n"
            + contents["SKILL.md"]}


def material_alias_entries(references) -> list[dict[str, object]]:
    """Assign deterministic short aliases M1, M2, ... in registration order."""
    entries: list[dict[str, object]] = []
    seen: set[str] = set()
    for item in references:
        if not isinstance(item, dict):
            continue
        ref_id = item.get("reference_ref")
        if not isinstance(ref_id, str) or not ref_id or ref_id in seen:
            continue
        seen.add(ref_id)
        alias = f"M{len(entries) + 1}"
        source = item.get("source") if isinstance(item.get("source"), dict) else {}
        entry: dict[str, object] = {
            "material_key": alias,
            "reference_ref": ref_id,
            "absolute_path": source.get("absolute_path", ""),
            "kind": source.get("kind", ""),
        }
        description = item.get("description")
        if isinstance(description, str) and description.strip():
            entry["description"] = description.strip()
        entries.append(entry)
    return entries


def material_alias_map(references) -> dict[str, str]:
    """Return deterministic {alias: reference_ref} mapping (e.g. {'M1': 'material:<sha256>'})."""
    return {
        str(entry["material_key"]): str(entry["reference_ref"])
        for entry in material_alias_entries(references)
    }


def _normalized_enum_keys(keys) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for key in keys:
        if isinstance(key, str):
            stripped = key.strip()
            if stripped and stripped not in seen:
                seen.add(stripped)
                result.append(stripped)
    return result


_MAX_INLINE_UNDERSTANDING_ENUM_KEYS = 100
_MAX_INLINE_REVISION_ENUM_KEYS = 250


def understanding_schema(*, references=False, lightweight=False, material_keys=None) -> dict[str, object]:
    keys = None if material_keys is None else _normalized_enum_keys(material_keys)
    if keys and len(keys) <= _MAX_INLINE_UNDERSTANDING_ENUM_KEYS:
        material_key_schema: dict[str, object] = {"type": "string", "enum": keys}
    else:
        material_key_schema = {"type": "string", "minLength": 1}
    citation: dict[str, object] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "material_key": dict(material_key_schema),
            "location": {"type": "string", "minLength": 1},
        },
        "required": ["material_key", "location"],
    }
    sources_schema: dict[str, object] = {"type": "array", "items": citation, "minItems": 0}
    material_item: dict[str, object] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "material_key": dict(material_key_schema),
            "summary": {"type": "string"},
            "read_status": {"type": "string", "enum": ["read", "partial", "unread"]},
            "unread_scope": {"type": "string"},
        },
        "required": ["material_key", "summary", "read_status", "unread_scope"],
    }
    materials_schema: dict[str, object] = {"type": "array", "items": material_item}
    if keys is not None and not keys:
        sources_schema["maxItems"] = 0
        materials_schema["maxItems"] = 0
    key_finding_item: dict[str, object] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "text": {"type": "string", "minLength": 1},
            "kind": {"type": "string", "enum": ["observed", "inferred"]},
            "sources": sources_schema,
        },
        "required": ["text", "kind", "sources"],
    }
    gap_item: dict[str, object] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "text": {"type": "string", "minLength": 1},
            "sources": dict(sources_schema),
        },
        "required": ["text", "sources"],
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "materials": materials_schema,
            "key_findings": {"type": "array", "items": key_finding_item},
            "gaps_and_conflicts": {"type": "array", "items": gap_item},
        },
        "required": ["materials", "key_findings", "gaps_and_conflicts"],
    }


def reassessment_schema(*, material_keys=None) -> dict[str, object]:
    def record(properties):
        return {"type": "object", "additionalProperties": False, "properties": properties, "required": list(properties)}

    string = {"type": "string", "minLength": 1}
    return record({
        "change_summary": string,
        "understanding": understanding_schema(references=True, lightweight=True, material_keys=material_keys),
        "literature_decisions": {
            "type": "array",
            "items": record({
                "snapshot_ref": string,
                "disposition": {"type": "string", "enum": ["retain", "discard"]},
                "reason": {"type": "string", "minLength": 1},
            }),
        },
    })


def revision_schema(*, references=False, lightweight=False, original_source_keys=None) -> dict[str, object]:
    keys = None if original_source_keys is None else _normalized_enum_keys(original_source_keys)
    if keys and len(keys) <= _MAX_INLINE_REVISION_ENUM_KEYS:
        material_keys_schema: dict[str, object] = {
            "type": "array",
            "items": {"type": "string", "enum": keys},
        }
    elif keys is not None and not keys:
        material_keys_schema = {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 0,
        }
    else:
        material_keys_schema = {"type": "array", "items": {"type": "string"}}
    correction = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "subject": {"type": "string", "minLength": 1},
            "disposition": {"type": "string", "enum": ["confirmed", "qualified", "contradicted", "unresolved"]},
            "explanation": {"type": "string", "minLength": 1},
            "material_keys": material_keys_schema,
            "citations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "paper_id": {"type": "string", "minLength": 1},
                        "locator": {"type": "string"},
                    },
                    "required": ["paper_id", "locator"],
                },
                "minItems": 1,
            },
        },
        "required": ["subject", "disposition", "explanation", "material_keys", "citations"],
    }
    if lightweight:
        return {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "search_assessment": {"type": "string", "minLength": 1},
                "corrections": {"type": "array", "items": correction},
            },
            "required": ["search_assessment", "corrections"],
        }
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "understanding": understanding_schema(references=references),
            "corrections": {"type": "array", "items": correction},
            "search_assessment": {"type": "string", "minLength": 1},
        },
        "required": ["understanding", "corrections", "search_assessment"],
    }


def validate_understanding(value, manifest, read_witness) -> dict[str, object]:
    del read_witness
    try:
        entries = {entry["material_key"]: entry for entry in manifest["entries"]}
        errors = _schema_validation_errors(understanding_schema(), value)
        if errors:
            raise CreationValidationError("creation_understanding_invalid", errors)
        normalized = copy.deepcopy(value)
        seen_keys: dict[str, dict[str, object]] = {}
        for item in normalized["materials"]:
            key = item["material_key"]
            if key not in entries:
                raise CreationValidationError(
                    "creation_understanding_invalid",
                    [f"materials: unknown material_key {key!r}"],
                )
            seen_keys[key] = item
        for key in entries:
            if key not in seen_keys:
                seen_keys[key] = {
                    "material_key": key,
                    "summary": "",
                    "read_status": "unread",
                    "unread_scope": _DEFAULT_UNREAD_DESCRIPTION,
                }
        normalized["materials"] = list(seen_keys.values())
        for block in _UNDERSTANDING_FINDING_BLOCKS:
            for idx, item in enumerate(normalized[block]):
                for c_idx, citation in enumerate(item["sources"]):
                    if citation["material_key"] not in entries:
                        raise CreationValidationError(
                            "creation_understanding_invalid",
                            [f"{block}[{idx}].sources[{c_idx}].material_key: unknown material_key {citation['material_key']!r}"],
                        )
        return normalized
    except CreationValidationError:
        raise
    except Exception as error:
        if isinstance(error, (OwnerConflict, SemanticMcpError)):
            raise
        raise OwnerConflict("creation_understanding_invalid") from error


def _resolve_host_reference_ref(witness_ref, references, *, alias_map=None):
    if not isinstance(witness_ref, str) or not witness_ref.strip():
        return None
    if witness_ref in references:
        return witness_ref
    token = witness_ref.strip()
    if token in references:
        return token
    effective_aliases = (
        alias_map
        if alias_map is not None
        else material_alias_map(references.values())
    )
    if token in effective_aliases and effective_aliases[token] in references:
        return effective_aliases[token]
    if token.startswith("host:"):
        host_token = token[5:]
        if host_token in references:
            return host_token
        if host_token in effective_aliases and effective_aliases[host_token] in references:
            return effective_aliases[host_token]
    try:
        candidate_path = Path(token)
        if not candidate_path.is_absolute():
            return None
        resolved_candidate = candidate_path.resolve()
    except (OSError, ValueError):
        return None
    matches = []
    for ref_id, entry in references.items():
        source = entry.get("source") if isinstance(entry, dict) else None
        abs_path = source.get("absolute_path") if isinstance(source, dict) else None
        if not isinstance(abs_path, str) or not abs_path:
            continue
        try:
            root = Path(abs_path).resolve()
        except (OSError, ValueError):
            continue
        if resolved_candidate == root:
            matches.append((len(root.parts), ref_id))
        elif source.get("kind") == "directory":
            try:
                resolved_candidate.relative_to(root)
            except ValueError:
                continue
            matches.append((len(root.parts), ref_id))
    if not matches:
        return None
    matches.sort(key=lambda item: item[0], reverse=True)
    return matches[0][1]


def _predecessor_host_cited_refs(predecessor):
    prior_references = {
        entry["reference_ref"]: entry
        for entry in predecessor.get("material_references", {}).get("references", [])
    }
    if not prior_references:
        return set()
    cited = set()
    understanding = predecessor.get("understanding", {})
    for block in _UNDERSTANDING_FINDING_BLOCKS:
        for item in understanding.get(block, []):
            for citation in item.get("sources", []):
                token = citation.get("material_key") or citation.get("witness_ref")
                ref = _resolve_host_reference_ref(token, prior_references)
                if ref is not None:
                    cited.add(ref)
    for item in understanding.get("materials", []):
        token = item.get("material_key")
        ref = _resolve_host_reference_ref(token, prior_references)
        if ref is not None:
            cited.add(ref)
    return cited


def validate_reference_understanding(value, inputs, identity=None, server_files=None, historical=(), inherited_selection=()):
    del identity, server_files, historical, inherited_selection
    if not isinstance(value, dict):
        raise CreationValidationError(
            "creation_understanding_invalid",
            ["$: expected a JSON object"],
        )
    normalized = copy.deepcopy(value)
    schema_errors = _schema_validation_errors(
        understanding_schema(references=True, lightweight=True),
        normalized,
    )
    if schema_errors:
        raise CreationValidationError("creation_understanding_invalid", schema_errors)

    references = {item["reference_ref"]: item for item in inputs.references}
    alias_map = material_alias_map(inputs.references)
    allowed_display = list(alias_map) if alias_map else sorted(references)
    errors: list[str] = []

    def default_partial_description(ref_id: str) -> str:
        source = references.get(ref_id, {}).get("source", {})
        if isinstance(source, dict) and source.get("kind") == "directory":
            return _DEFAULT_DIR_PARTIAL_DESCRIPTION
        return _DEFAULT_PARTIAL_DESCRIPTION

    merged_materials: dict[str, dict[str, object]] = {}
    for idx, item in enumerate(normalized["materials"]):
        raw_key = item["material_key"]
        key = _resolve_host_reference_ref(raw_key, references, alias_map=alias_map)
        if key is None:
            errors.append(
                f"materials[{idx}].material_key: unknown reference {raw_key!r} (expected one of {allowed_display})"
            )
            continue
        summary_text = item["summary"].strip()
        unread_scope = item["unread_scope"].strip()
        read_status = item["read_status"]
        if key not in merged_materials:
            merged_materials[key] = {
                "material_key": key,
                "summary": summary_text,
                "read_status": read_status,
                "unread_scope": unread_scope,
            }
        else:
            existing = merged_materials[key]
            if _COVERAGE_RANK[read_status] > _COVERAGE_RANK[existing["read_status"]]:
                existing["read_status"] = read_status
            if summary_text and summary_text not in str(existing["summary"]):
                existing["summary"] = (
                    f"{existing['summary']}；{summary_text}" if existing["summary"] else summary_text
                )
            if unread_scope and unread_scope not in str(existing["unread_scope"]):
                existing["unread_scope"] = (
                    f"{existing['unread_scope']}；{unread_scope}" if existing["unread_scope"] else unread_scope
                )

    for ref_id in references:
        if ref_id not in merged_materials:
            merged_materials[ref_id] = {
                "material_key": ref_id,
                "summary": "",
                "read_status": "unread",
                "unread_scope": _DEFAULT_UNREAD_DESCRIPTION,
            }

    for key, mat in merged_materials.items():
        if mat["read_status"] == "partial" and not str(mat["unread_scope"]).strip():
            mat["unread_scope"] = default_partial_description(key)
        elif mat["read_status"] == "unread" and not str(mat["unread_scope"]).strip():
            mat["unread_scope"] = _DEFAULT_UNREAD_DESCRIPTION

    for block in _UNDERSTANDING_FINDING_BLOCKS:
        for idx, item in enumerate(normalized[block]):
            normalized_sources: list[dict[str, object]] = []
            for c_idx, citation in enumerate(item["sources"]):
                raw_key = citation["material_key"]
                if _is_draft_self_citation(raw_key):
                    continue
                resolved = _resolve_host_reference_ref(raw_key, references, alias_map=alias_map)
                if resolved is None:
                    errors.append(
                        f"{block}[{idx}].sources[{c_idx}].material_key: unknown material reference {raw_key!r} (expected one of {allowed_display})"
                    )
                    continue
                normalized_sources.append({
                    "material_key": resolved,
                    "location": citation["location"].strip(),
                })
            item["sources"] = normalized_sources

    if errors:
        raise CreationValidationError("creation_understanding_invalid", errors)

    return {
        "materials": list(merged_materials.values()),
        "key_findings": normalized["key_findings"],
        "gaps_and_conflicts": normalized["gaps_and_conflicts"],
    }


def validate_revision_payload(
    revision: object,
    *,
    predecessor: dict[str, object] | None = None,
    ledger_papers: dict[str, object] | None = None,
    completion: str | None = None,
    prefix: str = "",
    validate_understanding_fn=None,
) -> tuple[dict[str, object], dict[str, object] | None]:
    del validate_understanding_fn
    root_label = prefix.rstrip(".") if prefix else "$"
    if not isinstance(revision, dict):
        raise CreationValidationError(
            "creation_revision_invalid",
            [f"{root_label}: expected a JSON object"],
        )
    normalized = copy.deepcopy(revision)
    allowed_top_keys = {"search_assessment", "corrections"}
    errors: list[str] = []
    for key in sorted(set(normalized) - allowed_top_keys):
        errors.append(f"{prefix}{key}: unexpected property {key!r}")

    if isinstance(normalized.get("corrections"), list):
        for corr in normalized["corrections"]:
            if isinstance(corr, dict):
                corr.setdefault("material_keys", [])
                if isinstance(corr.get("citations"), list):
                    for cite in corr["citations"]:
                        if isinstance(cite, dict):
                            cite.setdefault("locator", "")

    errors.extend(
        _schema_validation_errors(
            revision_schema(lightweight=True),
            {k: v for k, v in normalized.items() if k in allowed_top_keys},
            prefix=prefix,
        )
    )

    normalized_understanding: dict[str, object] | None = (
        copy.deepcopy(predecessor["understanding"])
        if isinstance(predecessor, dict) and isinstance(predecessor.get("understanding"), dict)
        else None
    )

    if not errors:
        if completion == "honest_empty" and normalized["corrections"]:
            errors.append(
                f"{prefix}corrections: honest_empty literature search cannot assert literature corrections (expected [])"
            )
        prior_ref_entries = (
            predecessor.get("material_references", {}).get("references", [])
            if isinstance(predecessor, dict)
            else []
        )
        prior_references: dict[str, dict[str, object]] = {}
        alias_map = material_alias_map(prior_ref_entries)
        valid_keys: set[str] = set()
        if isinstance(predecessor, dict):
            prior_references = {
                entry["reference_ref"]: entry
                for entry in prior_ref_entries
                if isinstance(entry, dict) and isinstance(entry.get("reference_ref"), str)
            }
            valid_keys = {
                item["material_key"]
                for item in predecessor.get("sources", [])
                if isinstance(item, dict) and isinstance(item.get("material_key"), str)
            } | set(prior_references)
        allowed_keys = sorted(valid_keys)
        allowed_orig_display = list(alias_map) if alias_map else allowed_keys
        known_papers = ledger_papers if isinstance(ledger_papers, dict) else {}
        allowed_papers = sorted(known_papers)

        for idx, correction in enumerate(normalized["corrections"]):
            norm_keys: list[str] = []
            for s_idx, src_key in enumerate(correction.get("material_keys", [])):
                if _is_draft_self_citation(src_key):
                    continue
                if valid_keys:
                    if src_key in valid_keys:
                        norm_keys.append(src_key)
                    else:
                        resolved = _resolve_host_reference_ref(
                            src_key,
                            prior_references,
                            alias_map=alias_map,
                        )
                        if resolved is not None and resolved in valid_keys:
                            norm_keys.append(resolved)
                        else:
                            errors.append(
                                f"{prefix}corrections[{idx}].material_keys[{s_idx}]: unknown material key {src_key!r} (expected one of {allowed_orig_display})"
                            )
                else:
                    norm_keys.append(src_key)
            correction["material_keys"] = norm_keys

            for l_idx, citation in enumerate(correction["citations"]):
                paper_id = citation["paper_id"]
                if known_papers and paper_id not in known_papers:
                    errors.append(
                        f"{prefix}corrections[{idx}].citations[{l_idx}].paper_id: unknown paper_id {paper_id!r} (expected one of {allowed_papers})"
                    )

    if errors:
        raise CreationValidationError("creation_revision_invalid", errors)
    return normalized, normalized_understanding


class CreationBasisMemory:
    def __init__(self, owner):
        self._owner = owner
        self._database = owner._database
        self.workspaces = None

    def query(self, basis_ref, expected_hash=None):
        with self._database.read() as connection:
            row = connection.execute(text("SELECT body_json,basis_hash FROM rm_creation_bases WHERE basis_ref=:ref"), {"ref": basis_ref}).first()
        if row is None:
            raise OwnerConflict("creation_basis_missing")
        body = json.loads(row.body_json)
        if canonical_hash(body) != row.basis_hash or expected_hash is not None and row.basis_hash != expected_hash:
            raise OwnerConflict("creation_basis_hash_invalid")
        return {**body, "basis_ref": basis_ref, "basis_hash": row.basis_hash}

    def prepared(self, initialization_id, draft_revision, draft_hash, inputs=None):
        with self._database.read() as connection:
            rows = connection.execute(text("SELECT basis_ref FROM rm_creation_bases WHERE initialization_id=:id "
                "AND draft_revision=:rev AND draft_hash=:hash AND (kind='prepared' OR (:inputs=1 AND kind='literature_revised')) "
                "AND ((:inputs=0 AND input_identity_hash IS NULL) OR (:inputs=1 AND input_identity_hash IS NOT NULL)) ORDER BY rowid DESC"),
                {"id": initialization_id, "rev": draft_revision, "hash": draft_hash, "inputs": int(inputs is not None)}).all()
        for row in rows:
            basis = self.query(row.basis_ref)
            if inputs is None:
                return basis
            if basis["input_identity"]["anchor"] != inputs.anchor.as_dict() or basis["input_identity"]["material_set_hash"] != inputs.set_hash:
                continue
            try:
                self.require_current(basis)
            except OwnerConflict as error:
                if error.code == "creation_input_stale":
                    continue
                raise
            return basis
        return None

    def reassessment_context(self, inputs):
        with self._database.read() as connection:
            rows = connection.execute(text("SELECT basis_ref FROM rm_creation_bases WHERE initialization_id=:id "
                "AND input_identity_hash IS NOT NULL ORDER BY rowid DESC"), {"id": inputs.anchor.ref}).all()
        predecessor = next((basis for row in rows if (basis := self.query(row.basis_ref))["input_identity"]["anchor"]["kind"] == inputs.anchor.kind), None)
        if predecessor is None:
            return None
        from meta_research.creation_inputs import CreationInputIdentity, ReadWitness, require_identity
        facts = []
        witnesses = {item["witness_ref"]: item for item in predecessor["input_identity"]["consumed"]}
        for inherited in predecessor.get("inherited_evidence", []):
            witnesses[inherited["witness"]["witness_ref"]] = inherited["witness"]
        for item in witnesses.values():
            try:
                require_identity(self.workspaces._hc, CreationInputIdentity(inputs.anchor, inputs.set_hash, (ReadWitness(**item),)))
                live, live_limit = True, None
            except OwnerConflict as error:
                live, live_limit = False, error.code
            historical = []
            for source in predecessor["sources"]:
                if source.get("binding") is None:
                    continue
                try:
                    self._historical_witness(predecessor, item, source["material_key"])
                    historical.append(source["material_key"])
                except OwnerConflict:
                    pass
            facts.append({"witness": item, "live_source_eligible": live, "live_source_limit": live_limit,
                "managed_history_keys": historical})
        current_references = {item["reference_ref"]: item for item in inputs.references}
        host_cited = [
            {
                "reference_ref": ref,
                "present_in_current_materials": ref in current_references,
                "absolute_path": (
                    current_references[ref]["source"]["absolute_path"]
                    if ref in current_references
                    else None
                ),
            }
            for ref in sorted(_predecessor_host_cited_refs(predecessor))
        ]
        return {
            "predecessor": self.public_basis_ref(self.reference(predecessor)),
            "prior_draft": predecessor.get("draft_context"),
            "prior_understanding": predecessor["understanding"],
            "current_materials": inputs.as_dict(),
            "prior_sources": self.source_views(predecessor),
            "prior_literature": self.public_literature_relations(self._literature_relations(predecessor)),
        }

    @staticmethod
    def public_basis_ref(value):
        if not isinstance(value, dict):
            return None
        return {
            "basis_ref": value.get("basis_ref"),
            "kind": value.get("kind"),
        }

    @staticmethod
    def public_literature_ref(value):
        if not isinstance(value, dict):
            return None
        def _strip_hashes(obj):
            if isinstance(obj, dict):
                return {
                    k: _strip_hashes(v)
                    for k, v in obj.items()
                    if not k.endswith("_hash") and k not in {"hash", "receipt", "execution_receipt", "payload_hash"}
                }
            if isinstance(obj, list):
                return [_strip_hashes(item) for item in obj]
            return obj
        return _strip_hashes(value)

    @classmethod
    def public_applicability(cls, value):
        if not isinstance(value, dict):
            return None
        out = copy.deepcopy(value)
        if "predecessor" in out:
            out["predecessor"] = cls.public_basis_ref(out["predecessor"])
        return out

    @classmethod
    def public_inherited_literature(cls, items):
        result = []
        for item in items or []:
            if not isinstance(item, dict):
                continue
            entry = copy.deepcopy(item)
            if "snapshot" in entry:
                entry["snapshot"] = cls.public_literature_ref(entry["snapshot"])
            if "original_basis" in entry:
                entry["original_basis"] = cls.public_basis_ref(entry["original_basis"])
            result.append(entry)
        return result

    @classmethod
    def public_literature_relations(cls, relations):
        return {
            snap_ref: {
                "snapshot": cls.public_literature_ref(rel["snapshot"]),
                "original_basis": cls.public_basis_ref(rel.get("original_basis")),
            }
            for snap_ref, rel in (relations or {}).items()
        }

    def _literature_relations(self, basis):
        relations = [copy.deepcopy(item) for item in basis.get("inherited_literature", [])]
        if basis.get("literature_snapshot") is not None:
            original = basis.get("literature_original_binding")
            if original is None:
                original = basis["predecessor"]
                while original is not None:
                    prior = self.query(original["basis_ref"], original["basis_hash"])
                    if prior.get("literature_snapshot") != basis["literature_snapshot"]:
                        break
                    original = prior.get("literature_original_binding") or prior["predecessor"]
                    if prior.get("literature_original_binding") is not None:
                        break
            relations.append({"snapshot": basis["literature_snapshot"], "original_basis": original})
        return {item["snapshot"]["snapshot_ref"]: item for item in relations}

    def _historical_witness(self, predecessor, witness, source_key):
        source = next((item for item in predecessor["sources"] if item["material_key"] == source_key), None)
        if (source is None or source.get("custody") != "managed" or source.get("binding") is None
            or source["source"].get("kind") != "original_file"
            or source["source"]["reference_ref"] != witness["reference_ref"]
            or source["source"]["path"] != witness["path"]
            or source["source"]["observation_ref"] != witness["observation_ref"]):
            raise OwnerConflict("creation_inheritance_invalid")
        content = self._read_source_bytes(predecessor, source_key, witness["offset"], witness["length"])
        if len(content) != witness["length"] or hashlib.sha256(content).hexdigest() != witness["chunk_sha256"]:
            raise OwnerConflict("creation_inheritance_invalid")
        return source

    def _apply_reassessment(self, inputs, predecessor_ref, delta):
        try:
            errors = _schema_validation_errors(reassessment_schema(), delta)
            if errors:
                raise CreationValidationError("creation_reassessment_invalid", errors)
            predecessor = self.query(predecessor_ref["basis_ref"], predecessor_ref.get("basis_hash"))
            anchor = predecessor["input_identity"]["anchor"]
            if (anchor["kind"], anchor["ref"]) != (inputs.anchor.kind, inputs.anchor.ref):
                raise CreationValidationError("creation_reassessment_invalid", ["predecessor: anchor mismatch"])
            understanding = validate_reference_understanding(delta["understanding"], inputs)
            prior_literature = self._literature_relations(predecessor)
            lit_decisions = {}
            for idx, item in enumerate(delta["literature_decisions"]):
                snap_ref = item["snapshot_ref"]
                if snap_ref in lit_decisions:
                    raise CreationValidationError(
                        "creation_reassessment_invalid",
                        [f"literature_decisions[{idx}].snapshot_ref: duplicate snapshot_ref {snap_ref!r}"],
                    )
                if snap_ref not in prior_literature:
                    raise CreationValidationError(
                        "creation_reassessment_invalid",
                        [f"literature_decisions[{idx}].snapshot_ref: unknown prior snapshot_ref {snap_ref!r}"],
                    )
                lit_decisions[snap_ref] = item
            missing_snaps = sorted(set(prior_literature) - set(lit_decisions))
            if missing_snaps:
                raise CreationValidationError(
                    "creation_reassessment_invalid",
                    [f"literature_decisions: missing decision for prior snapshot(s) {missing_snaps}"],
                )
            literature = []
            for snap_ref, decision in lit_decisions.items():
                if decision["disposition"] == "retain":
                    relation = prior_literature[snap_ref]
                    snapshot = self._owner.query_literature_snapshot(snap_ref)
                    if snapshot is None:
                        raise CreationValidationError(
                            "creation_reassessment_invalid",
                            [f"literature_decisions: retained snapshot {snap_ref!r} not found"],
                        )
                    literature.append({**copy.deepcopy(relation), "applicability": decision})
            applicability = {
                "predecessor": self.reference(predecessor),
                "change_summary": delta["change_summary"],
                "literature_decisions": list(delta["literature_decisions"]),
            }
            return understanding, literature, applicability
        except (OwnerConflict, CreationValidationError):
            raise
        except Exception as error:
            raise OwnerConflict("creation_reassessment_invalid") from error

    def require_current(self, basis, *, allow_draft_change: bool = False):
        from meta_research.creation_inputs import CreationInputIdentity, require_identity
        if basis.get("input_identity") is not None:
            identity = CreationInputIdentity.from_dict(basis["input_identity"])
            if identity.anchor.kind == "manual_question_creation" and "confirmed_seed" in basis.get("draft_context", {}):
                with self._database.read() as connection:
                    row = self.workspaces._hc._manual_creation._require_context(connection, identity.anchor.ref)
                seed = None if row.seed_json is None else json.loads(row.seed_json)
                if seed != basis["draft_context"]["confirmed_seed"]:
                    raise OwnerConflict("creation_input_stale")
            from meta_research.creation_inputs import ReadWitness
            live = tuple(ReadWitness(**item["witness"]) for item in basis.get("inherited_evidence", []) if item["kind"] == "live_source")
            inputs = require_identity(
                self.workspaces._hc,
                CreationInputIdentity(identity.anchor, identity.material_set_hash, identity.consumed + live),
                allow_draft_change=allow_draft_change,
            )
            for item in basis.get("inherited_evidence", []):
                if item["kind"] == "managed_history":
                    source = self._historical_witness(basis, item["witness"], item["selected_material_key"])
                    if source["binding"] != item["binding"] or source["sha256"] != item["content_hash"]:
                        raise OwnerConflict("creation_inheritance_invalid")
            for source in basis["sources"]:
                if source.get("inherited_from") is not None and source.get("custody") == "linked_local":
                    self._read_source_bytes(basis, source["material_key"], 0, 1)
            return inputs

    def _accept(self, body):
        from meta_research.owners.asset_lifecycle import assert_asset_payload_usable

        from meta_research.owners.common import short_ref_from_hash

        digest = canonical_hash(body)
        ref = short_ref_from_hash("creation_basis", digest)
        with self._database.fenced_write() as connection:
            assert_asset_payload_usable(connection, body["sources"])
            self.require_current(body)
            connection.execute(text("INSERT INTO rm_creation_bases (basis_ref,basis_hash,initialization_id,draft_revision,draft_hash,kind,body_json,input_identity_hash) VALUES (:ref,:hash,:id,:revision,:draft_hash,:kind,:body,:identity) ON CONFLICT(basis_ref) DO NOTHING"),
                {"ref": ref, "hash": digest, "id": body["draft"]["initialization_id"], "revision": body["draft"]["revision"],
                    "draft_hash": body["draft"]["hash"], "kind": body["kind"], "body": canonical_json(body),
                    "identity": (None if body.get("input_identity") is None else canonical_hash(body["input_identity"]))})
        return self.query(ref, digest)

    def read_workspace(self, body, entry, offset=0, limit=65536):
        from meta_research.root_workspace import _read_bytes, _relative_parts
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 65536:
            raise OwnerConflict("workspace_page_invalid")
        location = self.workspaces.bind_initialization(
            body["draft"]["initialization_id"], body["root_session_ref"]).location
        if location.workspace_ref != entry["workspace_ref"]:
            raise OwnerConflict("workspace_not_visible")
        if any(part.startswith(".delivery-") or part == ".delivery.json" for part in _relative_parts(entry["path"])):
            raise OwnerConflict("workspace_file_unsafe")
        content = _read_bytes(location.directory, entry["path"])
        digest = hashlib.sha256(content).hexdigest()
        if digest != entry["sha256"]:
            raise OwnerConflict("workspace_content_changed")
        end = min(len(content), offset + limit)
        return {**location.source(), "path": entry["path"], "sha256": digest, "offset": offset,
            "total_bytes": len(content), "next_offset": end if end < len(content) else None,
            "content": content[offset:end]}

    def accept_prepared(self, request, understanding):
        from meta_research.owners.research_memory import AssetIntakeRequest
        binding = {"initialization_id": request.initialization_id, "revision": request.draft_revision, "hash": request.draft_hash}
        body = {"schema_ref": "meta-research/creation-research-basis/v1", "kind": "prepared", "draft": binding,
            "root_session_ref": request.root_session_ref, "manifest": request.manifest,
            "manifest_hash": canonical_hash(request.manifest), "understanding": understanding,
            "sources": [], "predecessor": None, "literature_snapshot": None, "corrections": [], "search_assessment": None}
        understanding = validate_understanding(understanding, request.manifest,
            lambda entry, offset, length: self.read_workspace(body, entry, offset, length)["content"])
        materials_by_key = {item["material_key"]: item for item in understanding["materials"]}
        for entry in request.manifest["entries"]:
            source = {**entry, "binding": None, "selection_reason": None,
                "coverage": materials_by_key.get(entry["material_key"], {
                    "material_key": entry["material_key"], "summary": "",
                    "read_status": "unread", "unread_scope": _DEFAULT_UNREAD_DESCRIPTION,
                })}
            body["sources"].append(source)
        return self._accept(body)

    def accept_reference_prepared(self, request, result):
        inputs, identity, work = request.inputs, result.input_identity, result.work
        if (inputs is None or identity is None or work is None or work.sealed_identity != identity
            or work.operation.inputs != inputs or work.operation.operation_ref != request.job_ref
            or identity.anchor != inputs.anchor or identity.material_set_hash != inputs.set_hash):
            raise OwnerConflict("creation_input_identity_invalid")
        understanding = result.understanding
        literature, applicability = [], None
        if result.reassessment is not None:
            if request.reassessment is None:
                raise OwnerConflict("creation_reassessment_invalid")
            understanding, literature, applicability = self._apply_reassessment(
                inputs, request.reassessment["predecessor"], result.reassessment
            )
        elif request.reassessment is not None:
            raise OwnerConflict("creation_reassessment_required")
        else:
            understanding = validate_reference_understanding(understanding, inputs)
        materials_by_key = {item["material_key"]: item for item in understanding["materials"]}
        body = {"schema_ref": "meta-research/creation-research-basis/v4", "kind": "prepared",
            "draft": {"initialization_id": inputs.anchor.ref, "revision": request.draft_revision, "hash": request.draft_hash},
            "root_session_ref": request.root_session_ref, "manifest": empty_manifest(),
            "manifest_hash": canonical_hash(empty_manifest()), "material_references": inputs.as_dict(),
            "input_identity": identity.as_dict(), "understanding": understanding, "draft_context": request.draft,
            "sources": [], "predecessor": None if applicability is None else applicability["predecessor"],
            "literature_snapshot": None, "corrections": [], "search_assessment": None}
        if applicability is not None:
            body.update(applicability=applicability, inherited_literature=literature)
        self.require_current(body)
        for entry in inputs.references:
            body["sources"].append({"material_key": entry["reference_ref"], "relative_path": entry["source"]["absolute_path"],
                "reference": entry, "source": {"kind": "material_reference", "reference_ref": entry["reference_ref"]},
                "coverage": materials_by_key[entry["reference_ref"]], "selection_reason": None, "binding": None,
                "custody": None, "intake_state": None})
        accepted = self._accept(body)
        work.cleanup_after_acceptance(accepted)
        return accepted

    def accept_revision(self, predecessor, snapshot, revision, result=None):
        from meta_research.creation_inputs import CreationInputIdentity, MaterialSet, ReadWitness
        references = predecessor.get("input_identity") is not None
        identity = None
        try:
            self.require_current(predecessor)
            if references:
                identity = CreationInputIdentity.from_dict(predecessor["input_identity"])
                if result is not None and result.input_identity is not None:
                    current = result.input_identity
                    if (result.work is None or result.work.sealed_identity != current or current.anchor != identity.anchor
                        or current.material_set_hash != identity.material_set_hash):
                        raise CreationValidationError(
                            "creation_revision_invalid",
                            ["input_identity: revision input_identity does not match sealed work or predecessor anchor"],
                        )
                    consumed = {item.witness_ref: item for item in (*identity.consumed, *current.consumed)}
                    identity = CreationInputIdentity(identity.anchor, identity.material_set_hash, tuple(consumed.values()))
                inputs = MaterialSet(identity.anchor, tuple(predecessor["material_references"]["references"]))
                live = tuple(ReadWitness(**item["witness"]) for item in predecessor.get("inherited_evidence", []) if item["kind"] == "live_source")
                historical = tuple(ReadWitness(**item["witness"]) for item in predecessor.get("inherited_evidence", []) if item["kind"] == "managed_history")
                inherited_selection = tuple(item["source"] for item in predecessor["sources"] if item.get("inherited_from") is not None)
                effective_identity = CreationInputIdentity(identity.anchor, identity.material_set_hash, identity.consumed + live)

                def _validate_u(candidate_u):
                    return validate_reference_understanding(
                        candidate_u,
                        inputs,
                        effective_identity,
                        self.workspaces.server_files,
                        historical,
                        inherited_selection,
                    )
            else:
                def _validate_u(candidate_u):
                    return validate_understanding(
                        candidate_u,
                        predecessor["manifest"],
                        lambda entry, offset, length: self.read_source(predecessor, entry["material_key"], offset, length)["content"],
                    )

            metadata = self._owner.read_literature_snapshot_metadata(snapshot["snapshot_ref"])
            ledger = self._owner.read_literature_proposal_evidence(snapshot["snapshot_ref"])
            ledger_body = metadata.get("papers_ledger") or ledger.get("papers_ledger") or {}
            ledger_papers = ledger_body.get("papers", {}) if isinstance(ledger_body, dict) else {}

            normalized_revision, normalized_understanding = validate_revision_payload(
                revision,
                predecessor=predecessor,
                ledger_papers=ledger_papers,
                completion=metadata.get("completion"),
                validate_understanding_fn=_validate_u,
            )
            if normalized_understanding is None:
                normalized_understanding = copy.deepcopy(predecessor["understanding"])
        except OwnerConflict:
            raise
        except Exception as error:
            raise CreationValidationError(
                "creation_revision_invalid",
                [f"$: {error}"],
            ) from error
        materials_by_key = {item["material_key"]: item for item in normalized_understanding.get("materials", [])}
        body = {key: value for key, value in predecessor.items() if key not in {"basis_ref", "basis_hash"}}
        body.update(
            kind="literature_revised",
            predecessor=self.reference(predecessor),
            literature_snapshot=snapshot,
            literature_original_binding=self.reference(predecessor),
            understanding=normalized_understanding,
            corrections=normalized_revision["corrections"],
            sources=[{**source, "coverage": materials_by_key.get(source["material_key"], source["coverage"])} for source in predecessor["sources"]],
            search_assessment={"assessment": normalized_revision["search_assessment"], "completion": metadata["completion"], "limitations": metadata["limitations"]},
        )
        if identity is not None:
            body["input_identity"] = identity.as_dict()
        accepted = self._accept(body)
        if result is not None and result.work is not None:
            result.work.cleanup_after_acceptance(accepted)
        return accepted

    def accept_consumed(self, predecessor, result):
        from meta_research.creation_inputs import CreationInputIdentity
        if predecessor.get("input_identity") is None:
            return predecessor
        prior = CreationInputIdentity.from_dict(predecessor["input_identity"])
        current = result.input_identity
        if (current is None or result.work is None or result.work.sealed_identity != current
            or current.anchor != prior.anchor or current.material_set_hash != prior.material_set_hash):
            raise OwnerConflict("creation_input_identity_invalid")
        consumed = {item.witness_ref: item for item in (*prior.consumed, *current.consumed)}
        combined = CreationInputIdentity(prior.anchor, prior.material_set_hash, tuple(consumed.values()))
        if combined == prior:
            self.require_current(predecessor)
            result.work.cleanup_after_acceptance(predecessor)
            return predecessor
        body = {key: value for key, value in predecessor.items() if key not in {"basis_ref", "basis_hash"}}
        body.update(input_identity=combined.as_dict(), predecessor=self.reference(predecessor))
        accepted = self._accept(body)
        result.work.cleanup_after_acceptance(accepted)
        return accepted

    @staticmethod
    def reference(basis):
        return {"basis_ref": basis["basis_ref"], "basis_hash": basis["basis_hash"], "kind": basis["kind"]}

    def associate_question(self, question, basis):
        exact = self.query(basis["basis_ref"], basis["basis_hash"])
        self._owner._quest_verifier.verify_accepted_question_binding(question)
        question = question.as_dict()
        payload = {"question": question, "basis": self.reference(exact)}
        with self._database.write() as connection:
            row = connection.execute(text("SELECT binding_json FROM rm_question_creation_bases WHERE question_ref=:question"), {"question": question["question_ref"]}).first()
            if row is not None and json.loads(row.binding_json) != payload:
                raise OwnerConflict("question_creation_basis_conflict")
            connection.execute(text("INSERT INTO rm_question_creation_bases(question_ref,quest_ref,basis_ref,binding_json) VALUES(:question,:quest,:basis,:body) ON CONFLICT(question_ref) DO NOTHING"),
                {"question": question["question_ref"], "quest": question["quest_ref"], "basis": exact["basis_ref"], "body": canonical_json(payload)})
        return self.reference(exact)

    def for_question(self, question_ref, quest_ref=None):
        with self._database.read() as connection:
            row = connection.execute(text("SELECT * FROM rm_question_creation_bases WHERE question_ref=:question"), {"question": question_ref}).first()
        if row is None:
            return None
        if quest_ref is not None and row.quest_ref != quest_ref:
            raise OwnerConflict("creation_basis_quest_unbound")
        value = json.loads(row.binding_json)
        return self.query(value["basis"]["basis_ref"], value["basis"]["basis_hash"])

    @staticmethod
    def _lookup_source(basis, material_key):
        source = next((entry for entry in basis["sources"] if entry["material_key"] == material_key), None)
        if source is None:
            raise OwnerConflict("creation_source_unbound")
        return source

    def _read_source_bytes(self, basis, material_key, offset=0, limit=1) -> bytes:
        source = self._lookup_source(basis, material_key)
        if source["binding"] is not None:
            return self._owner.read_asset_verified_bytes(
                source["binding"]["version_ref"], offset=offset, limit=limit
            )
        return self.read_source(basis, material_key, offset, max(1, limit))["content"]

    def read_source(self, basis, material_key, offset=0, limit=65536):
        source = self._lookup_source(basis, material_key)
        if source["binding"] is None:
            if basis.get("input_identity") is not None:
                from meta_research.creation_inputs import material_bytes
                self.require_current(basis)
                reference = source["reference"]
                with self.workspaces.server_files._open_reference(reference["source"], "") as (_, details):
                    if details["kind"] != "file":
                        retained = self._retained_original_files(basis, reference["reference_ref"])
                        retained_keys = ", ".join(item["material_key"] for item in retained if item.get("material_key"))
                        correction = "This reference describes a directory, not file content. Use a retained file's exact reader. entry_path does not select creation source files."
                        if retained_keys:
                            correction = f"{correction} Retained material_keys: {retained_keys}."
                        raise OwnerConflict("creation_source_file_required", {
                            "basis_ref": basis["basis_ref"],
                            "material_key": material_key,
                            "correction": correction,
                            "retained_files": retained,
                        })
                page = self.workspaces.server_files.read(reference["source"], path="",
                    observation_ref=details["observation_ref"], offset=offset, max_bytes=limit)
                return {**page, "content": material_bytes(page)}
            return self.read_workspace(basis, source, offset, limit)
        page = self._owner.read_asset_content_page(source["binding"]["version_ref"], offset=offset, limit=limit)
        if page.get("text") is None and "media_type" in page:
            return {**page, "content": None}
        content = page.get("text")
        if isinstance(content, str):
            content = base64.b64decode(content) if page.get("encoding") == "base64" else content.encode("utf-8")
        elif "content" in page:
            content = page["content"]
            if isinstance(content, str):
                content = content.encode("utf-8")
        return {**page, "content": content}

    @staticmethod
    def _retained_original_files(basis, reference_ref, source_quest_ref=None):
        files = []
        for item in basis["sources"]:
            if (
                item["binding"] is not None
                and item.get("source", {}).get("kind") == "original_file"
                and item["source"]["reference_ref"] == reference_ref
            ):
                reader = canonical_reader(
                    "research_memory.content.read",
                    {
                        "source_ref": item["binding"]["version_ref"],
                        "version_ref": item["binding"]["version_ref"],
                    },
                    source_quest_ref=source_quest_ref,
                )
                files.append(
                    {
                        "material_key": item["material_key"],
                        "relative_path": item["relative_path"],
                        "binding": item["binding"],
                        "reader": reader,
                    }
                )
        return files

    def source_views(self, basis, *, source_quest_ref=None):
        views = []
        for source in basis["sources"]:
            binding = source["binding"]
            if binding is not None:
                reader = canonical_reader(
                    "research_memory.content.read",
                    {"source_ref": binding["version_ref"], "version_ref": binding["version_ref"]},
                    source_quest_ref=source_quest_ref,
                )
            else:
                reader = canonical_reader(
                    "research_memory.creation_basis.read",
                    {
                        "basis_ref": basis["basis_ref"],
                        "view": "source",
                        "material_key": source["material_key"],
                    },
                    source_quest_ref=source_quest_ref,
                )
            view = {**source, "reader": reader}
            reference = source.get("reference", {})
            if binding is None and reference.get("source", {}).get("kind") == "directory":
                view.update(reader=None, read_status="directory_reference",
                    retained_files=self._retained_original_files(basis, reference["reference_ref"], source_quest_ref=source_quest_ref))
            views.append(view)
        return views

    def citation_view(self, basis, citation):
        token = citation.get("witness_ref") or citation.get("material_key")
        item = next((item for item in basis["input_identity"]["consumed"] if item["witness_ref"] == token), None)
        provenance = {"kind": "current_operation"}
        if item is None:
            inherited = next((item for item in basis.get("inherited_evidence", [])
                if item["witness"]["witness_ref"] == token), None)
            if inherited is not None:
                item = inherited["witness"]
                provenance = {key: value for key, value in inherited.items() if key != "witness"}
            else:
                references = {
                    entry["reference_ref"]: entry
                    for entry in basis.get("material_references", {}).get("references", [])
                }
                host_ref = _resolve_host_reference_ref(token, references)
                if host_ref is not None:
                    source = references[host_ref]["source"]
                    return {
                        "witness_ref": token,
                        "reference_ref": host_ref,
                        "material_key": host_ref,
                        "path": source["absolute_path"],
                        "location": citation["location"],
                        "provenance": {"kind": "host_direct"},
                    }
                if basis.get("predecessor") is None:
                    raise OwnerConflict("creation_inheritance_invalid")
                predecessor = self.query(basis["predecessor"]["basis_ref"], basis["predecessor"]["basis_hash"])
                return {**self.citation_view(predecessor, citation), "provenance": {
                    "kind": "historical_identity", "predecessor": basis["predecessor"]}}
        return {**item, "material_key": item["reference_ref"], "location": citation["location"], "provenance": provenance}

    def understanding_view(self, basis):
        understanding = basis["understanding"]
        return {
            "materials": copy.deepcopy(understanding.get("materials", [])),
            "key_findings": copy.deepcopy(understanding.get("key_findings", [])),
            "gaps_and_conflicts": copy.deepcopy(understanding.get("gaps_and_conflicts", [])),
            "applicability": self.public_applicability(basis.get("applicability")),
            "inherited_literature": self.public_inherited_literature(basis.get("inherited_literature", [])),
        }

    def project(self, basis, literature, binding):
        self.require_current(basis)
        public_basis = self.public_basis_ref(self.reference(basis))
        payload = {"basis": self.reference(basis), "literature": literature}
        documents = {
            "basis.json": canonical_json({
                **public_basis,
                "reader": canonical_reader("research_memory.creation_basis.read", {
                    "basis_ref": basis["basis_ref"],
                    "view": "understanding",
                }),
            }).encode(),
            "understanding.json": canonical_json(basis["understanding"]).encode(),
            "sources.json": canonical_json(self.source_views(basis)).encode(),
        }
        if basis.get("applicability") is not None:
            documents["applicability.json"] = canonical_json(self.public_applicability(basis["applicability"])).encode()
        if basis.get("inherited_literature"):
            from meta_research.owners.research_memory import project_literature_snapshot_for_agent

            documents["inherited-literature.json"] = canonical_json([{
                **item,
                "evidence": project_literature_snapshot_for_agent(
                    self._owner.read_literature_proposal_evidence(item["snapshot"]["snapshot_ref"]),
                    snapshot_metadata=self._owner.read_literature_snapshot_metadata(item["snapshot"]["snapshot_ref"]),
                ),
                "reader": canonical_reader("research_memory.content.read", {
                    "source_ref": item["snapshot"]["snapshot_ref"],
                    "version_ref": item["snapshot"]["snapshot_ref"],
                }),
            } for item in self.public_inherited_literature(basis["inherited_literature"])]).encode()
        if literature is not None:
            from meta_research.owners.research_memory import project_literature_snapshot_for_agent

            source_snap = literature.get("source_snapshot")
            lit_snapshot_ref = (
                source_snap.get("snapshot_ref")
                if isinstance(source_snap, dict) and source_snap.get("snapshot_ref")
                else literature["snapshot_ref"]
            )
            metadata = self._owner.read_literature_snapshot_metadata(lit_snapshot_ref)
            projected_lit = project_literature_snapshot_for_agent(
                literature,
                snapshot_metadata=metadata,
            )
            documents["literature.json"] = canonical_json(projected_lit).encode()
            snapshot_ref = projected_lit["snapshot_ref"]
            documents["papers.json"] = canonical_json(metadata.get("papers_ledger") or metadata["papers"]).encode()
            documents["literature-reader.json"] = canonical_json(canonical_reader("research_memory.content.read",
                {"source_ref": snapshot_ref, "entry_path": "summary.md"})).encode()
        manifest = []
        if binding.location.context_generation is not None:
            destination = self.workspaces.destination_for_manual_creation(binding.location.request_ref,
                binding.location.root_session_ref, binding.location.context_generation)
        else:
            destination = self.workspaces.destination_for_initialization(basis["draft"]["initialization_id"], basis["root_session_ref"])
        if destination.location.workspace_ref != binding.location.workspace_ref:
            raise OwnerConflict("creation_context_workspace_invalid")
        items = [(".creation-context/" + path, content) for path, content in sorted(documents.items())]
        for start in range(0, len(items), 100):
            receipt = self.workspaces.deliver(destination, delivery_ref="creation-context:" + canonical_hash({
                "basis": payload, "workspace": binding.seal(), "start": start}), files=tuple(items[start:start + 100]))
            manifest.extend(receipt["files"])
        basis_path = next(item["path"] for item in manifest if item["path"].endswith("/.creation-context/basis.json"))
        return {"relative_root": basis_path.removesuffix("/basis.json"), "manifest": manifest, "context_hash": canonical_hash(manifest)}


def read_creation_basis(memory, runtime, collaboration, context, arguments, *, advancement_engine=None):
    try:
        basis_ref = arguments.get("basis_ref")
        exact_request_basis = None
        if context.phase == "creation_materials":
            operation = collaboration._creation_material_operation(context)
            operation.authorize(context)
            work = getattr(operation, "work", None)
            if basis_ref is None and work is not None and isinstance(work.read_basis, dict):
                basis_ref = work.read_basis.get("basis_ref")
            if not isinstance(basis_ref, str) or not basis_ref:
                raise OwnerConflict("creation_basis_missing")
            basis = memory.creation_bases.query(basis_ref)
            historical = work is not None and work.read_basis_historical
            identity = basis.get("input_identity")
            if work is not None and work.read_basis != memory.creation_bases.reference(basis):
                raise OwnerConflict("creation_basis_unbound")
            if historical:
                if identity is None or (identity["anchor"]["kind"], identity["anchor"]["ref"]) != (operation.inputs.anchor.kind, operation.inputs.anchor.ref):
                    raise OwnerConflict("creation_basis_unbound")
            else:
                if (identity is None or identity["anchor"] != operation.inputs.anchor.as_dict()
                    or identity["material_set_hash"] != operation.inputs.set_hash):
                    raise OwnerConflict("creation_basis_unbound")
                memory.creation_bases.require_current(basis)
            scope = {}
            exact_request_basis = memory.creation_bases.reference(basis)
        else:
            if arguments.get("source_quest_ref") is not None:
                from meta_research.research_content import _reading_quest
                quest_ref = _reading_quest(
                    runtime,
                    context,
                    source_quest_ref=arguments["source_quest_ref"],
                    human_collaboration=collaboration,
                )
                scope = {"quest_ref": quest_ref}
            else:
                scope = runtime.verify_root_agent_runtime_scope(root_kind=context.root_kind, run_ref=context.run_ref,
                    attempt_ref=context.attempt_ref, root_session_ref=context.root_session_ref,
                    fence_ref=context.fence_ref, runtime_binding_hash=context.capability_binding_hash)
                if context.root_kind == "deepfetch":
                    run = runtime.query_deepfetch_run_by_ref(context.run_ref)
                    request = collaboration.query_deepfetch_request(run.request_ref)
                    if request is None:
                        ae = (
                            advancement_engine
                            if advancement_engine is not None
                            else getattr(collaboration, "_advancement_engine", None)
                        )
                        if ae is not None:
                            request = ae.query_autonomous_deepfetch_request_by_ref(run.request_ref)
                    if request is None:
                        raise OwnerConflict("creation_basis_unbound")
                    exact_request_basis = request.scope.get("creation_basis")
                    if basis_ref is None and isinstance(exact_request_basis, dict):
                        basis_ref = exact_request_basis.get("basis_ref")
            if not isinstance(basis_ref, str) or not basis_ref:
                raise OwnerConflict("creation_basis_missing")
            basis = memory.creation_bases.query(basis_ref)
        if exact_request_basis is not None:
            if exact_request_basis != memory.creation_bases.reference(basis):
                raise OwnerConflict("creation_basis_unbound")
        elif scope.get("quest_ref"):
            with memory._database.read() as connection:
                visible = connection.execute(text("SELECT 1 FROM rm_question_creation_bases WHERE quest_ref=:quest AND basis_ref=:basis"),
                    {"quest": scope["quest_ref"], "basis": basis["basis_ref"]}).first()
            if visible is None:
                raise OwnerConflict("creation_basis_unbound")
        else:
            raise OwnerConflict("creation_basis_unbound")
        if arguments["view"] == "source":
            if "material_key" not in arguments:
                raise SemanticMcpError("semantic_input_schema_mismatch", {
                    "path": ["material_key"],
                    "message": "material_key is required for view=source.",
                    "correction": "Pass one material_key from view=understanding sources[] along with view='source'.",
                })
            req_offset = int(arguments.get("offset", 0))
            req_limit = int(arguments.get("limit", DEFAULT_BYTE_PAGE_LIMIT))
            page = memory.creation_bases.read_source(basis, arguments["material_key"], req_offset, req_limit)
            content = page.pop("content", None)
            if "entries" in page:
                return {**page, "basis_ref": basis["basis_ref"]}
            if "total_bytes" in page:
                return {**page, "source_ref": basis["basis_ref"], "basis_ref": basis["basis_ref"]}
            if isinstance(content, bytes):
                obs = page.get("observation")
                raw_total = page.get("total_bytes")
                total_bytes = (
                    int(raw_total)
                    if isinstance(raw_total, int)
                    else (int(obs["size"]) if isinstance(obs, dict) and "size" in obs else req_offset + len(content))
                )
                entry_p = page.get("entry_path") or page.get("path") or None
                access_p = page.get("access_path")
                decoded_text, consumed, is_binary = decode_utf8_window(
                    content,
                    offset=req_offset,
                    limit=req_limit,
                    total_bytes=total_bytes,
                    peek=content[:4],
                    entry_path=entry_p,
                )
                if is_binary:
                    return binary_byte_page(
                        source_ref=basis["basis_ref"],
                        entry_path=entry_p,
                        media_type="application/octet-stream",
                        total_bytes=total_bytes,
                        access_path=access_p,
                        basis_ref=basis["basis_ref"],
                    )
                complete = (total_bytes == 0 and req_offset == 0) or (req_offset + consumed >= total_bytes)
                return text_byte_page(
                    source_ref=basis["basis_ref"],
                    entry_path=entry_p,
                    text=decoded_text or "",
                    offset=req_offset,
                    next_offset=None if complete else req_offset + consumed,
                    total_bytes=total_bytes,
                    complete=complete,
                    access_path=access_p,
                    basis_ref=basis["basis_ref"],
                )
            return {**page, "basis_ref": basis["basis_ref"]}
        if arguments["view"] == "literature":
            relation = memory.creation_bases._literature_relations(basis).get(arguments.get("snapshot_ref"))
            if relation is None:
                raise OwnerConflict("creation_literature_unbound")
            snapshot = relation["snapshot"]
            if memory.query_literature_snapshot(snapshot["snapshot_ref"]).snapshot_hash != snapshot["snapshot_hash"]:
                raise OwnerConflict("creation_literature_unbound")
            page = memory.read_literature_content_page(snapshot["snapshot_ref"],
                entry_path=arguments.get("entry_path"), offset=arguments.get("offset", 0), limit=int(arguments.get("limit", DEFAULT_BYTE_PAGE_LIMIT)))
            return {
                **page,
                "snapshot": memory.creation_bases.public_literature_ref(snapshot),
                "original_basis": memory.creation_bases.public_basis_ref(relation["original_basis"]),
            }
        value = {
            "understanding": memory.creation_bases.understanding_view(basis),
            "sources": memory.creation_bases.source_views(basis, source_quest_ref=arguments.get("source_quest_ref")),
            "corrections": basis["corrections"],
            "search_assessment": basis["search_assessment"],
            "literature_snapshot": memory.creation_bases.public_literature_ref(basis["literature_snapshot"]),
            "predecessor": memory.creation_bases.public_basis_ref(basis["predecessor"]),
            "applicability": memory.creation_bases.public_applicability(basis.get("applicability")),
            "inherited_literature": memory.creation_bases.public_inherited_literature(basis.get("inherited_literature", [])),
        }
        return {
            **context_read_page(value, path=[], offset=arguments.get("offset", 0), limit=int(arguments.get("limit", DEFAULT_BYTE_PAGE_LIMIT)), source_ref=basis["basis_ref"]),
            "basis_ref": basis["basis_ref"],
        }
    except (OwnerConflict, ContextReadError) as error:
        raise SemanticMcpError(error.code, error.details) from error
    except KeyError as error:
        raise SemanticMcpError("creation_basis_unbound") from error


def creation_basis_operations(memory, runtime, collaboration, *, advancement_engine=None):
    def read(context, arguments):
        return read_creation_basis(
            memory,
            runtime,
            collaboration,
            context,
            arguments,
            advancement_engine=advancement_engine,
        )
    return (SemanticOperation(
        semantic_operation_id="research_memory.creation_basis.read",
        owning_module="research_memory",
        description=(
            "Read the authorized existing-work basis (3-block MaterialUnderstanding, source file, or retained prior literature). "
            "basis_ref is optional when bound on the channel or unique. No hash parameter is accepted or returned. "
            "Companion may pass source_quest_ref for another currently HC-authorized Quest. "
            "DeepFetch can read its bound basis and retained prior snapshots with view=literature and snapshot_ref."
        ),
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "source_quest_ref": {"type": "string", "minLength": 1, "maxLength": 256},
                "basis_ref": {"type": "string", "minLength": 1, "maxLength": 256},
                "view": {"type": "string", "enum": ["understanding", "source", "literature"]},
                "material_key": {"type": "string"},
                "snapshot_ref": {"type": "string", "minLength": 1},
                "entry_path": {"type": "string", "minLength": 1},
                "offset": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 65536, "default": DEFAULT_BYTE_PAGE_LIMIT},
            },
            "required": ["view"],
        },
        output_schema={"type": "object"},
        error_descriptions={
            "creation_basis_missing": "No creation basis was found or bound for this channel.",
            "creation_basis_unbound": "The requested basis_ref is outside the caller's authorized scope.",
            "creation_literature_unbound": "The requested snapshot_ref is not bound to this creation basis.",
            "creation_source_file_required": "The requested material_key refers to a directory, not a single file.",
        },
        handler=read,
    ),)
