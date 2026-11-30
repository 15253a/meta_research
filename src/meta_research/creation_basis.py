from __future__ import annotations

import base64
import copy
import hashlib
import json
import mimetypes
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from sqlalchemy import text

from meta_research.context_presentation import ContextReadError, context_read_page
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation
from meta_research.resource_preparation import prepared_resource


UNDERSTANDING_FIELDS = (
    "material_composition", "work_already_done", "claims_and_conditions",
    "conflicts", "gaps", "unfinished_questions",
)

SEALED_RETRYABLE_UNDERSTANDING_CODES = frozenset({
    "creation_understanding_invalid",
    "creation_reassessment_invalid",
})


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
    repair_feedback: dict[str, object] | None = None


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
    proposal_fork_native_session_ref: str | None
    revision: dict[str, object] | None = None
    input_identity: object | None = None
    work: object | None = None


def empty_manifest() -> dict[str, object]:
    return {"entries": [], "submissions": []}


def empty_understanding() -> dict[str, object]:
    return {**{key: [] for key in UNDERSTANDING_FIELDS}, "coverage": [], "selection": []}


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


def understanding_schema(*, references=False) -> dict[str, object]:
    citation = {"type": "object", "additionalProperties": False, "properties": {
        "material_key": {"type": "string"}, "offset": {"type": "integer", "minimum": 0},
        "length": {"type": "integer", "minimum": 1, "maximum": 65536},
        "chunk_sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
        "location": {"type": "string", "minLength": 1}},
        "required": ["material_key", "offset", "length", "chunk_sha256", "location"]}
    statement = {"type": "object", "additionalProperties": False, "properties": {
        "ref": {"type": "string", "minLength": 1}, "text": {"type": "string", "minLength": 1},
        "kind": {"type": "string", "enum": ["reported_work", "agent_inference"]},
        "conditions": {"type": "array", "items": {"type": "string"}},
        "sources": {"type": "array", "items": citation}},
        "required": ["ref", "text", "kind", "conditions", "sources"]}
    coverage = {"type": "object", "additionalProperties": False, "properties": {
        "material_key": {"type": "string"}, "kind": {"type": "string", "enum": ["read", "partial", "unread"]},
        "read_ranges": {"type": "array", "items": citation},
        "unread_description": {"type": "string"}},
        "required": ["material_key", "kind", "read_ranges", "unread_description"]}
    selection = {"type": "object", "additionalProperties": False, "properties": {
        "material_key": {"type": "string"}, "reason": {"type": "string", "minLength": 1}},
        "required": ["material_key", "reason"]}
    if references:
        citation = {"type": "object", "additionalProperties": False,
            "properties": {"witness_ref": {"type": "string", "minLength": 1,
                "description": "An actual current read or an explicitly accepted inherited witness, retaining its original operation identity."},
                           "location": {"type": "string", "minLength": 1}},
            "required": ["witness_ref", "location"]}
        statement["properties"]["sources"]["items"] = citation
        coverage["properties"]["read_ranges"]["items"] = citation
        original = {"type": "object", "additionalProperties": False, "properties": {
            "kind": {"const": "original_file"}, "reference_ref": {"type": "string", "minLength": 1},
            "path": {"type": "string"}, "observation_ref": {"type": "string", "minLength": 1}},
            "required": ["kind", "reference_ref", "path", "observation_ref"]}
        work = {"type": "object", "additionalProperties": False, "properties": {
            "kind": {"const": "work_file"}, "work_ref": {"type": "string", "minLength": 1},
            "path": {"type": "string", "minLength": 1}, "trial_ref": {"type": ["string", "null"]}},
            "required": ["kind", "work_ref", "path", "trial_ref"]}
        selection = {"type": "object", "additionalProperties": False, "properties": {
            "source": {"oneOf": [original, work]},
            "custody": {"type": "string", "enum": ["managed", "linked_local"]},
            "reason": {"type": "string", "minLength": 1}}, "required": ["source", "custody", "reason"]}
    statements = {}
    for key in UNDERSTANDING_FIELDS:
        item = statement
        if references and key not in {"material_composition", "gaps", "unfinished_questions"}:
            item = {**statement, "properties": {**statement["properties"],
                "sources": {**statement["properties"]["sources"], "minItems": 1}}}
        statements[key] = {"type": "array", "items": item}
    return {"type": "object", "additionalProperties": False, "properties": {
        **statements,
        "coverage": {
            "type": "array",
            "items": coverage,
            "description": "Exactly one coverage entry per registered material reference (unique material_key); merge multiple inspected files from one directory into read_ranges.",
        },
        "selection": {"type": "array", "items": selection}},
        "required": [*UNDERSTANDING_FIELDS, "coverage", "selection"]}


def reassessment_schema():
    def record(properties):
        return {"type": "object", "additionalProperties": False, "properties": properties, "required": list(properties)}

    string = {"type": "string", "minLength": 1}
    strings = {"type": "array", "items": string}
    return record({
        "predecessor": record({"basis_ref": string, "basis_hash": string, "kind": string}),
        "change_assessment": string,
        "decisions": {"type": "array", "items": record({
            "prior_statement_ref": string,
            "disposition": {"enum": ["retain", "replace", "needs_recheck", "out_of_scope"]},
            "explanation": string, "applicable_conditions": strings,
            "affected_scope": {"type": "string"},
            "creation_limit": {"enum": ["none", "required_first_question", "future_research"]},
            "replacement_refs": strings})},
        "additions": {**understanding_schema(references=True), "description": "Only new statements and new selections, plus complete current entrance coverage. Managed history cannot count as a current read range."},
        "inherited_evidence": {"type": "array", "description": "Each witness_ref appears at most once. Use eligible live_source with unchanged observation and bytes for current reuse. managed_history requires an exact inherited managed selected version and supports historical content only. Never emit both kinds for one witness. Retain selected versions separately in inherited_selection_keys; managed custody does not require a managed_history entry for a live witness.", "items": record({
            "kind": {"enum": ["live_source", "managed_history"]}, "witness_ref": string,
            "selected_material_key": {"type": ["string", "null"]}})},
        "inherited_selection_keys": {**strings, "description": "Reuse exact selected versions independently of witness disposition. A live_source witness may also retain its managed selected version here without a second inherited_evidence entry."},
        "literature_decisions": {"type": "array", "items": record({
            "snapshot_ref": string, "snapshot_hash": string,
            "disposition": {"enum": ["retain", "needs_recheck", "out_of_scope"]},
            "applicable_conditions": strings, "affected_scope": {"type": "string"},
            "limitations": string})}})


def revision_schema(*, references=False) -> dict[str, object]:
    return {"type": "object", "additionalProperties": False, "properties": {
        "understanding": understanding_schema(references=references),
        "corrections": {"type": "array", "items": {"type": "object", "additionalProperties": False,
            "properties": {"prior_statement_ref": {"type": "string"},
                "disposition": {"type": "string", "enum": ["confirmed", "qualified", "contradicted", "unresolved"]},
                "explanation": {"type": "string", "minLength": 1},
                "original_sources": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                "literature_sources": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                    "properties": {"paper_id": {"type": "string", "minLength": 1},
                        "locator": {"type": "string", "minLength": 1}}, "required": ["paper_id", "locator"]}, "minItems": 1}},
            "required": ["prior_statement_ref", "disposition", "explanation", "original_sources", "literature_sources"]}},
        "search_assessment": {"type": "string", "minLength": 1}},
        "required": ["understanding", "corrections", "search_assessment"]}


def _understanding_conflict(code: str, error: Exception) -> OwnerConflict:
    """Wrap a creation validation failure while preserving its concrete reason."""
    return OwnerConflict(
        code,
        details={"reason": str(error), "error_type": type(error).__name__},
    )


def _validate_coverage_keys(
    entries: list[dict[str, object]], expected_keys: set[str]
) -> dict[str, dict[str, object]]:
    """Verify that coverage lists each registered material_key exactly once."""
    coverage: dict[str, dict[str, object]] = {}
    duplicates: list[str] = []
    for entry in entries:
        key = str(entry["material_key"])
        if key in coverage and key not in duplicates:
            duplicates.append(key)
        coverage[key] = entry
    if duplicates:
        raise ValueError(f"duplicate coverage material_key: {', '.join(duplicates)}")
    if set(coverage) != expected_keys:
        missing = sorted(expected_keys - set(coverage))
        extra = sorted(set(coverage) - expected_keys)
        raise ValueError(f"coverage material_keys mismatch: missing={missing}, unexpected={extra}")
    return coverage


def accept_understanding_with_single_repair(
    request: InitializationUnderstandingRequest,
    *,
    understand,
    accept,
    checkpoint_native=None,
):
    """Run understanding and allow at most one same-session repair on schema/reference rejection."""
    result = understand(request)
    if checkpoint_native is not None and result.companion_native_session_ref is not None:
        checkpoint_native(result.companion_native_session_ref)
    try:
        return accept(request, result, prior_consumed=(), prior_works=())
    except OwnerConflict as error:
        if (
            error.code not in SEALED_RETRYABLE_UNDERSTANDING_CODES
            or request.repair_feedback is not None
            or result.companion_native_session_ref is None
        ):
            raise
        repair_request = replace(
            request,
            job_ref=request.job_ref + ":repair",
            companion_native_session_ref=result.companion_native_session_ref,
            repair_feedback={"failure_code": error.code, **(error.details or {})},
        )
        repair_result = understand(repair_request)
        if checkpoint_native is not None and repair_result.companion_native_session_ref is not None:
            checkpoint_native(repair_result.companion_native_session_ref)
        prior_consumed = () if result.input_identity is None else result.input_identity.consumed
        prior_works = () if result.work is None else (result.work,)
        return accept(
            repair_request,
            repair_result,
            prior_consumed=prior_consumed,
            prior_works=prior_works,
        )


def validate_understanding(value, manifest, read_witness) -> dict[str, object]:
    from jsonschema import Draft202012Validator
    try:
        Draft202012Validator(understanding_schema()).validate(value)
        entries = {entry["material_key"]: entry for entry in manifest["entries"]}
        coverage = _validate_coverage_keys(value["coverage"], set(entries))
        checked = set()

        def witness(citation):
            entry = entries[citation["material_key"]]
            offset, length = citation["offset"], citation["length"]
            if offset + length > entry["bytes"]:
                raise ValueError("range")
            key = canonical_hash(citation)
            if key not in checked:
                content = read_witness(entry, offset, length)
                if len(content) != length or hashlib.sha256(content).hexdigest() != citation["chunk_sha256"]:
                    raise ValueError("witness")
                checked.add(key)

        for key, item in coverage.items():
            ranges = item["read_ranges"]
            if item["kind"] == "unread" and ranges or item["kind"] != "unread" and not ranges:
                raise ValueError(f"coverage kind/read_ranges mismatch for {key}")
            if item["kind"] != "read" and not item["unread_description"].strip():
                raise ValueError(f"unread_description required for {key}")
            for citation in ranges:
                if citation["material_key"] != key:
                    raise ValueError(f"coverage source mismatch for {key}")
                witness(citation)
            ordered = sorted((c["offset"], c["offset"] + c["length"]) for c in ranges)
            if any(end > following for (_, end), (following, _) in zip(ordered, ordered[1:])):
                raise ValueError(f"overlapping coverage ranges for {key}")
            if item["kind"] == "read" and (ordered[0][0] != 0 or ordered[-1][1] != entries[key]["bytes"]
                    or any(end != following for (_, end), (following, _) in zip(ordered, ordered[1:]))):
                raise ValueError(f"incomplete read coverage for {key}")
        refs = set()
        for field in UNDERSTANDING_FIELDS:
            for idx, statement in enumerate(value[field]):
                if statement["ref"] in refs:
                    raise ValueError(f"duplicate statement ref: {statement['ref']}")
                refs.add(statement["ref"])
                if field not in {"material_composition", "gaps", "unfinished_questions"} and not statement["sources"]:
                    raise ValueError(f"unsupported content at {field}[{idx}] ({statement['ref']})")
                for citation in statement["sources"]:
                    if coverage[citation["material_key"]]["kind"] == "unread":
                        raise ValueError(f"unread claim at {field}[{idx}] ({statement['ref']})")
                    witness(citation)
        selection = [item["material_key"] for item in value["selection"]]
        if len(set(selection)) != len(selection) or not set(selection).issubset(entries):
            raise ValueError("selection")
    except Exception as error:
        if isinstance(error, (OwnerConflict, SemanticMcpError)):
            raise
        raise _understanding_conflict("creation_understanding_invalid", error) from error
    return value


def _resolve_host_reference_ref(witness_ref, references):
    if not isinstance(witness_ref, str) or not witness_ref.strip():
        return None
    if witness_ref in references:
        return witness_ref
    if witness_ref.startswith("host:") and witness_ref[5:] in references:
        return witness_ref[5:]
    try:
        candidate_path = Path(witness_ref)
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
    mcp_refs = {
        item["witness_ref"]
        for item in predecessor.get("input_identity", {}).get("consumed", [])
    }
    for inherited in predecessor.get("inherited_evidence", []):
        mcp_refs.add(inherited["witness"]["witness_ref"])
    cited = set()
    understanding = predecessor.get("understanding", {})
    for field in UNDERSTANDING_FIELDS:
        for statement in understanding.get(field, []):
            for citation in statement.get("sources", []):
                token = citation.get("witness_ref")
                if token in mcp_refs:
                    continue
                ref = _resolve_host_reference_ref(token, prior_references)
                if ref is not None:
                    cited.add(ref)
    for item in understanding.get("coverage", []):
        for citation in item.get("read_ranges", []):
            token = citation.get("witness_ref")
            if token in mcp_refs:
                continue
            ref = _resolve_host_reference_ref(token, prior_references)
            if ref is not None:
                cited.add(ref)
    return cited


def validate_reference_understanding(value, inputs, identity, server_files, historical=(), inherited_selection=()):
    from jsonschema import Draft202012Validator
    try:
        Draft202012Validator(understanding_schema(references=True)).validate(value)
        references = {item["reference_ref"]: item for item in inputs.references}
        witnesses = {item.witness_ref: item for item in identity.consumed}
        historical = {item.witness_ref: item for item in historical}
        coverage = _validate_coverage_keys(value["coverage"], set(references))

        def resolve_citation(citation, *, field_path: str):
            token = citation["witness_ref"]
            if token in witnesses:
                item = witnesses[token]
                if item.reference_ref not in references:
                    raise ValueError(f"{field_path} witness source not in current references: {token!r}")
                return item, False
            host_ref = _resolve_host_reference_ref(token, references)
            if host_ref is not None:
                return host_ref, True
            raise ValueError(f"{field_path} witness source unresolved: {token!r}")

        for cov_idx, (key, item) in enumerate(coverage.items()):
            resolved = [
                resolve_citation(citation, field_path=f"coverage[{cov_idx}].read_ranges[{r_idx}]")
                for r_idx, citation in enumerate(item["read_ranges"])
            ]
            if any((part if is_host else part.reference_ref) != key for part, is_host in resolved):
                raise ValueError(f"coverage[{cov_idx}] ({key}) read_ranges reference mismatch")
            if item["kind"] == "unread" and resolved or item["kind"] != "unread" and not resolved:
                raise ValueError(f"coverage[{cov_idx}] ({key}) kind/read_ranges mismatch")
            if item["kind"] != "read" and not item["unread_description"].strip():
                raise ValueError(f"coverage[{cov_idx}] ({key}) requires non-empty unread_description")
            if item["kind"] == "read":
                if references[key]["source"]["kind"] != "file":
                    raise ValueError(f"coverage[{cov_idx}] ({key}) directory incomplete: must use partial or unread")
                if not any(is_host for _, is_host in resolved):
                    ranges = [part for part, _ in resolved]
                    if any(part.path for part in ranges):
                        raise ValueError(f"coverage[{cov_idx}] ({key}) directory incomplete")
                    with server_files._open_reference(references[key]["source"], "") as (_, details):
                        size = int(details["size"])
                    ordered = sorted(set((part.offset, part.offset + part.length) for part in ranges))
                    cursor = 0
                    for start, end in ordered:
                        if start > cursor:
                            raise ValueError(f"coverage[{cov_idx}] ({key}) incomplete read")
                        cursor = max(cursor, end)
                    if cursor != size:
                        raise ValueError(f"coverage[{cov_idx}] ({key}) incomplete read")
        statement_refs = set()
        for field in UNDERSTANDING_FIELDS:
            for st_idx, statement in enumerate(value[field]):
                if statement["ref"] in statement_refs:
                    raise ValueError(f"duplicate statement ref: {statement['ref']}")
                statement_refs.add(statement["ref"])
                if field not in {"material_composition", "gaps", "unfinished_questions"} and not statement["sources"]:
                    raise ValueError(f"unsupported content at {field}[{st_idx}] ({statement['ref']})")
                for src_idx, citation in enumerate(statement["sources"]):
                    if citation["witness_ref"] in historical:
                        continue
                    target, is_host = resolve_citation(citation, field_path=f"{field}[{st_idx}].sources[{src_idx}]")
                    target_ref = target if is_host else target.reference_ref
                    if coverage[target_ref]["kind"] == "unread":
                        raise ValueError(f"unread claim at {field}[{st_idx}] ({statement['ref']}) for {target_ref}")
        selected = set()
        for sel_idx, item in enumerate(value["selection"]):
            source = item["source"]
            key = canonical_hash(source)
            if key in selected:
                raise ValueError(f"duplicate selection at selection[{sel_idx}]")
            selected.add(key)
            if source["kind"] == "original_file" and source["reference_ref"] not in references and source not in inherited_selection:
                raise ValueError(f"selection source unresolved at selection[{sel_idx}]")
    except (OwnerConflict, SemanticMcpError):
        raise
    except Exception as error:
        raise _understanding_conflict("creation_understanding_invalid", error) from error
    return value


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
        return {"predecessor": self.reference(predecessor), "prior_draft": predecessor.get("draft_context"),
            "prior_understanding": predecessor["understanding"], "current_materials": inputs.as_dict(),
            "evidence_facts": facts, "host_cited_references": host_cited,
            "prior_sources": self.source_views(predecessor),
            "prior_literature": self._literature_relations(predecessor)}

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
        content = self.read_source(predecessor, source_key, witness["offset"], max(1, witness["length"]))["content"]
        if len(content) != witness["length"] or hashlib.sha256(content).hexdigest() != witness["chunk_sha256"]:
            raise OwnerConflict("creation_inheritance_invalid")
        return source

    def _compose_reassessment(self, inputs, delta):
        from jsonschema import Draft202012Validator
        from meta_research.creation_inputs import CreationInputIdentity, ReadWitness, require_identity
        try:
            Draft202012Validator(reassessment_schema()).validate(delta)
            predecessor = self.query(delta["predecessor"]["basis_ref"], delta["predecessor"]["basis_hash"])
            anchor = predecessor["input_identity"]["anchor"]
            if (anchor["kind"], anchor["ref"]) != (inputs.anchor.kind, inputs.anchor.ref) or self.reference(predecessor) != delta["predecessor"]:
                raise ValueError("predecessor context")
            originals = {item["ref"]: (field, item) for field in UNDERSTANDING_FIELDS for item in predecessor["understanding"][field]}
            decisions = {item["prior_statement_ref"]: item for item in delta["decisions"]}
            if len(decisions) != len(delta["decisions"]) or set(decisions) != set(originals):
                raise ValueError("statement decisions")
            understanding = copy.deepcopy(delta["additions"])
            additions = {item["ref"] for field in UNDERSTANDING_FIELDS for item in understanding[field]}
            if additions & set(originals):
                raise ValueError("new statement refs")
            for ref, decision in decisions.items():
                if decision["disposition"] == "retain":
                    if decision["replacement_refs"]:
                        raise ValueError("retain replacement")
                    field, statement = originals[ref]
                    understanding[field].append(copy.deepcopy(statement))
                elif decision["disposition"] == "replace":
                    if not decision["replacement_refs"] or not set(decision["replacement_refs"]).issubset(additions):
                        raise ValueError("replacement refs")
                elif decision["replacement_refs"] or not decision["affected_scope"].strip() or decision["creation_limit"] == "none":
                    raise ValueError("excluded scope")
            prior_witnesses = {item["witness_ref"]: item for item in predecessor["input_identity"]["consumed"]}
            for inherited in predecessor.get("inherited_evidence", []):
                prior_witnesses[inherited["witness"]["witness_ref"]] = inherited["witness"]
            prior_host_refs = _predecessor_host_cited_refs(predecessor)
            current_references = {item["reference_ref"]: item for item in inputs.references}
            inherited = []
            seen = set()
            seen_host_refs = set()
            selected = {item["material_key"]: item for item in predecessor["sources"] if item.get("binding") is not None}
            keys = delta["inherited_selection_keys"]
            if len(set(keys)) != len(keys) or not set(keys).issubset(selected):
                raise ValueError("inherited selection")
            if any(new["source"] == old["source"] and new["custody"] == old["custody"]
                for new in understanding["selection"] for old in selected.values()):
                raise ValueError("existing selection must be inherited")
            for item in delta["inherited_evidence"]:
                witness_ref = item["witness_ref"]
                if witness_ref in prior_witnesses:
                    witness = prior_witnesses[witness_ref]
                    if witness["witness_ref"] in seen:
                        raise ValueError("duplicate inherited evidence")
                    seen.add(witness["witness_ref"])
                    if item["kind"] == "live_source":
                        if item["selected_material_key"] is not None:
                            raise ValueError("live binding")
                        require_identity(self.workspaces._hc, CreationInputIdentity(inputs.anchor, inputs.set_hash, (ReadWitness(**witness),)))
                        proof = {}
                    else:
                        if item["selected_material_key"] not in keys:
                            raise ValueError("history selection")
                        source = self._historical_witness(predecessor, witness, item["selected_material_key"])
                        proof = {"binding": source["binding"], "content_hash": source["sha256"]}
                    inherited.append({**item, **proof, "predecessor": self.reference(predecessor), "witness": witness})
                else:
                    if item["kind"] != "live_source" or item["selected_material_key"] is not None:
                        raise ValueError("unknown inherited evidence")
                    host_ref = _resolve_host_reference_ref(witness_ref, current_references)
                    if host_ref is None or host_ref not in prior_host_refs:
                        raise ValueError("unknown inherited evidence")
                    if witness_ref in seen or host_ref in seen_host_refs:
                        raise ValueError("duplicate inherited evidence")
                    seen.add(witness_ref)
                    seen_host_refs.add(host_ref)
            inherited_sources = [copy.deepcopy(selected[key]) for key in keys]
            for source in inherited_sources:
                source["inherited_from"] = self.reference(predecessor)
                self.read_source(predecessor, source["material_key"], 0, 1)
            prior_literature = self._literature_relations(predecessor)
            literature_decisions = {item["snapshot_ref"]: item for item in delta["literature_decisions"]}
            if len(literature_decisions) != len(delta["literature_decisions"]) or set(literature_decisions) != set(prior_literature):
                raise ValueError("literature decisions")
            literature = []
            for ref, decision in literature_decisions.items():
                relation = prior_literature[ref]
                if relation["snapshot"]["snapshot_hash"] != decision["snapshot_hash"]:
                    raise ValueError("literature hash")
                if decision["disposition"] == "retain":
                    snapshot = self._owner.query_literature_snapshot(ref)
                    if snapshot.snapshot_hash != decision["snapshot_hash"]:
                        raise ValueError("literature snapshot")
                    literature.append({**copy.deepcopy(relation), "applicability": decision})
            applicability = {"predecessor": self.reference(predecessor), "change_assessment": delta["change_assessment"],
                "decisions": [{**item, "prior_text": originals[item["prior_statement_ref"]][1]["text"]} for item in delta["decisions"]],
                "literature_decisions": delta["literature_decisions"]}
            return understanding, inherited, inherited_sources, literature, applicability
        except OwnerConflict:
            raise
        except Exception as error:
            raise _understanding_conflict("creation_reassessment_invalid", error) from error

    def require_current(self, basis):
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
            inputs = require_identity(self.workspaces._hc, CreationInputIdentity(identity.anchor, identity.material_set_hash, identity.consumed + live))
            for item in basis.get("inherited_evidence", []):
                if item["kind"] == "managed_history":
                    source = self._historical_witness(basis, item["witness"], item["selected_material_key"])
                    if source["binding"] != item["binding"] or source["sha256"] != item["content_hash"]:
                        raise OwnerConflict("creation_inheritance_invalid")
            for source in basis["sources"]:
                if source.get("inherited_from") is not None and source.get("custody") == "linked_local":
                    self.read_source(basis, source["material_key"], 0, 1)
            return inputs

    def _accept(self, body):
        from meta_research.owners.asset_lifecycle import assert_asset_payload_usable

        digest = canonical_hash(body)
        ref = "creation_basis_" + digest[:32]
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
        validate_understanding(understanding, request.manifest,
            lambda entry, offset, length: self.read_workspace(body, entry, offset, length)["content"])
        selection = {item["material_key"]: item["reason"] for item in understanding["selection"]}
        for entry in request.manifest["entries"]:
            source = {**entry, "binding": None, "selection_reason": selection.get(entry["material_key"]),
                "coverage": next(item for item in understanding["coverage"] if item["material_key"] == entry["material_key"])}
            if entry["material_key"] in selection:
                chunks = []
                for offset in range(0, entry["bytes"], 65536):
                    chunks.append(self.read_workspace(body, entry, offset)["content"])
                content = b"".join(chunks)
                if hashlib.sha256(content).hexdigest() != entry["sha256"]:
                    raise OwnerConflict("creation_source_changed")
                accepted = self._owner.submit_asset_intake(AssetIntakeRequest(source_kind="file", custody_mode="managed",
                    display_name=Path(entry["relative_path"]).name, media_type=mimetypes.guess_type(entry["relative_path"])[0] or "application/octet-stream",
                    content=content, provenance={"kind": "external_existing_work", "origin": entry["origin"],
                        "initialization_id": request.initialization_id, "material_key": entry["material_key"]}, origin_quest_ref=None),
                    idempotency_key="creation-source:" + canonical_hash({"id": request.initialization_id, "key": entry["material_key"]}))
                if accepted.status != "accepted" or accepted.asset is None:
                    raise OwnerConflict("creation_source_not_accepted")
                source["binding"] = accepted.asset.as_binding().as_dict()
            body["sources"].append(source)
        return self._accept(body)

    def accept_reference_prepared(self, request, result, *, prior_consumed=(), prior_works=()):
        from meta_research.owners.research_memory import AssetIntakeRequest
        from meta_research.creation_inputs import CreationInputIdentity, ReadWitness, require_identity
        inputs, identity, work = request.inputs, result.input_identity, result.work
        if (inputs is None or identity is None or work is None or work.sealed_identity != identity
            or work.operation.inputs != inputs or work.operation.operation_ref != request.job_ref
            or identity.anchor != inputs.anchor or identity.material_set_hash != inputs.set_hash):
            raise OwnerConflict("creation_input_identity_invalid")
        if prior_consumed:
            require_identity(
                self.workspaces._hc,
                CreationInputIdentity(inputs.anchor, inputs.set_hash, tuple(prior_consumed)),
            )
            merged_consumed = {item.witness_ref: item for item in prior_consumed}
            for item in identity.consumed:
                merged_consumed[item.witness_ref] = item
            identity = CreationInputIdentity(
                identity.anchor, identity.material_set_hash, tuple(merged_consumed.values())
            )
        understanding = result.understanding
        inherited, inherited_sources, literature, applicability = [], [], [], None
        if result.reassessment is not None:
            if request.reassessment is None or result.reassessment.get("predecessor") != request.reassessment["predecessor"]:
                raise OwnerConflict("creation_reassessment_invalid")
            understanding, inherited, inherited_sources, literature, applicability = self._compose_reassessment(inputs, result.reassessment)
        elif request.reassessment is not None:
            raise OwnerConflict("creation_reassessment_required")
        live = tuple(ReadWitness(**item["witness"]) for item in inherited if item["kind"] == "live_source")
        historical = tuple(ReadWitness(**item["witness"]) for item in inherited if item["kind"] == "managed_history")
        effective = CreationInputIdentity(identity.anchor, identity.material_set_hash, identity.consumed + live)
        validate_reference_understanding(understanding, inputs, effective, self.workspaces.server_files, historical)
        new_selection = list(understanding["selection"])
        understanding = copy.deepcopy(understanding)
        understanding["selection"].extend({"source": source["source"], "custody": source["custody"],
            "reason": source["selection_reason"]} for source in inherited_sources)
        if len({canonical_hash(item["source"]) for item in understanding["selection"]}) != len(understanding["selection"]):
            raise OwnerConflict("creation_reassessment_invalid")
        coverage = {item["material_key"]: item for item in understanding["coverage"]}
        body = {"schema_ref": "meta-research/creation-research-basis/v2", "kind": "prepared",
            "draft": {"initialization_id": inputs.anchor.ref, "revision": request.draft_revision, "hash": request.draft_hash},
            "root_session_ref": request.root_session_ref, "manifest": empty_manifest(),
            "manifest_hash": canonical_hash(empty_manifest()), "material_references": inputs.as_dict(),
            "input_identity": identity.as_dict(), "understanding": understanding, "draft_context": request.draft,
            "sources": inherited_sources, "predecessor": None if applicability is None else applicability["predecessor"],
            "literature_snapshot": None, "corrections": [], "search_assessment": None}
        if applicability is not None:
            body.update(schema_ref="meta-research/creation-research-basis/v3", applicability=applicability,
                inherited_evidence=inherited, inherited_literature=literature)
        self.require_current(body)
        for entry in inputs.references:
            body["sources"].append({"material_key": entry["reference_ref"], "relative_path": entry["source"]["absolute_path"],
                "reference": entry, "source": {"kind": "material_reference", "reference_ref": entry["reference_ref"]},
                "coverage": coverage[entry["reference_ref"]], "selection_reason": None, "binding": None,
                "custody": None, "intake_state": None})
        available_works = {w.work_ref: w for w in (work, *prior_works) if w is not None}
        for selected in new_selection:
            source = selected["source"]
            if source["kind"] == "work_file":
                owner_work = available_works.get(source["work_ref"])
                if owner_work is None:
                    raise OwnerConflict("creation_work_unbound")
            else:
                owner_work = work
            retained = owner_work.retain_source(source)
            locator = (retained["original_locator"] if selected["custody"] == "linked_local"
                       and source["kind"] == "original_file" else retained["locator"])
            source_key = "selected_file_" + canonical_hash(selected)
            relative_path = source["path"] or Path(locator).name
            provenance = {"kind": "external_existing_work" if source["kind"] == "original_file" else "creation_work_result",
                "creation_anchor": inputs.anchor.as_dict(), "operation_ref": owner_work.operation.operation_ref,
                "source": source, "input_identity_hash": identity.digest, "custody_ref": retained["custody_ref"]}
            accepted = self._owner.submit_asset_intake(AssetIntakeRequest(source_kind="local_path", custody_mode=selected["custody"],
                display_name=Path(relative_path).name, media_type=mimetypes.guess_type(relative_path)[0] or "application/octet-stream",
                source_locator=locator, provenance=provenance, origin_quest_ref=None, asynchronous=True),
                idempotency_key="creation-selected:" + canonical_hash({"custody": retained["custody_ref"], "selection": selected}),
                effect_scope=lambda: self.require_current(body))
            if accepted.status == "queued":
                self._owner._process_asset_job(accepted.job_ref, effect_scope=lambda: self.require_current(body))
                accepted = self._owner.query_asset_intake(accepted.job_ref)
            if accepted.status != "accepted" or accepted.asset is None:
                raise OwnerConflict("creation_source_not_accepted")
            if accepted.asset.content_hash != retained["sha256"]:
                raise OwnerConflict("creation_source_changed")
            body["sources"].append({"material_key": source_key, "relative_path": relative_path, "source": source,
                "bytes": retained["bytes"], "sha256": retained["sha256"], "custody": selected["custody"],
                "custody_ref": retained["custody_ref"], "selection_reason": selected["reason"], "intake_state": "accepted",
                "binding": accepted.asset.as_binding().as_dict(),
                "coverage": (coverage[source["reference_ref"]] if source["kind"] == "original_file" else {
                    "kind": "partial", "read_ranges": [], "unread_description": "Result of the sealed native operation; input witnesses describe the original entrance."})})
        accepted = self._accept(body)
        for item in available_works.values():
            item.cleanup_after_acceptance(accepted)
        return accepted

    def accept_revision(self, predecessor, snapshot, revision, result=None):
        from jsonschema import Draft202012Validator
        from meta_research.creation_inputs import CreationInputIdentity, MaterialSet
        references = predecessor.get("input_identity") is not None
        identity = None
        try:
            self.require_current(predecessor)
            Draft202012Validator(revision_schema(references=references)).validate(revision)
            if references:
                identity = CreationInputIdentity.from_dict(predecessor["input_identity"])
                if result is not None and result.input_identity is not None:
                    current = result.input_identity
                    if (result.work is None or result.work.sealed_identity != current or current.anchor != identity.anchor
                        or current.material_set_hash != identity.material_set_hash):
                        raise ValueError("revision identity")
                    consumed = {item.witness_ref: item for item in (*identity.consumed, *current.consumed)}
                    identity = CreationInputIdentity(identity.anchor, identity.material_set_hash, tuple(consumed.values()))
                inputs = MaterialSet(identity.anchor, tuple(predecessor["material_references"]["references"]))
                from meta_research.creation_inputs import ReadWitness
                live = tuple(ReadWitness(**item["witness"]) for item in predecessor.get("inherited_evidence", []) if item["kind"] == "live_source")
                historical = tuple(ReadWitness(**item["witness"]) for item in predecessor.get("inherited_evidence", []) if item["kind"] == "managed_history")
                validate_reference_understanding(revision["understanding"], inputs,
                    CreationInputIdentity(identity.anchor, identity.material_set_hash, identity.consumed + live),
                    self.workspaces.server_files, historical,
                    tuple(item["source"] for item in predecessor["sources"] if item.get("inherited_from") is not None))
            else:
                validate_understanding(revision["understanding"], predecessor["manifest"],
                    lambda entry, offset, length: self.read_source(predecessor, entry["material_key"], offset, length)["content"])
            if revision["understanding"]["selection"] != predecessor["understanding"]["selection"]:
                raise ValueError("selection changed")
            metadata = self._owner.read_literature_snapshot_metadata(snapshot["snapshot_ref"])
            ledger = self._owner.read_literature_proposal_evidence(snapshot["snapshot_ref"])
            ledger_body = metadata.get("papers_ledger") or ledger.get("papers_ledger") or {}
            ledger_papers = ledger_body.get("papers", {}) if isinstance(ledger_body, dict) else {}
            refs = {statement["ref"] for key in UNDERSTANDING_FIELDS for statement in predecessor["understanding"][key]}
            keys = {item["material_key"] for item in predecessor["sources"]}
            for correction in revision["corrections"]:
                if correction["prior_statement_ref"] not in refs or not set(correction["original_sources"]).issubset(keys):
                    raise ValueError("correction source")
                for citation in correction["literature_sources"]:
                    paper = ledger_papers.get(citation["paper_id"])
                    if paper is None:
                        raise ValueError("paper")
                    locators = paper.get("reading", {}).get("evidence_locators", [])
                    if not any(citation["locator"] == item.get("id") for item in locators):
                        raise ValueError("locator")
            if metadata["completion"] == "honest_empty" and revision["corrections"]:
                raise ValueError("empty correction")
        except OwnerConflict:
            raise
        except Exception as error:
            raise OwnerConflict("creation_revision_invalid") from error
        coverage = {item["material_key"]: item for item in revision["understanding"]["coverage"]}
        body = {key: value for key, value in predecessor.items() if key not in {"basis_ref", "basis_hash"}}
        body.update(kind="literature_revised", predecessor=self.reference(predecessor),
            literature_snapshot=snapshot, literature_original_binding=self.reference(predecessor),
            understanding=revision["understanding"], corrections=revision["corrections"],
            sources=[{**source, "coverage": coverage.get(source["material_key"], source["coverage"])} for source in predecessor["sources"]],
            search_assessment={"assessment": revision["search_assessment"], "completion": metadata["completion"], "limitations": metadata["limitations"]})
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

    def read_source(self, basis, material_key, offset=0, limit=65536):
        source = next((entry for entry in basis["sources"] if entry["material_key"] == material_key), None)
        if source is None:
            raise OwnerConflict("creation_source_unbound")
        if source["binding"] is None:
            if basis.get("input_identity") is not None:
                from meta_research.creation_inputs import material_bytes
                self.require_current(basis)
                reference = source["reference"]
                with self.workspaces.server_files._open_reference(reference["source"], "") as (_, details):
                    if details["kind"] != "file":
                        raise OwnerConflict("creation_source_file_required", {
                            "basis_ref": basis["basis_ref"], "basis_hash": basis["basis_hash"],
                            "material_key": material_key,
                            "correction": "This reference describes a directory, not file content. Use a retained file's exact reader. entry_path does not select creation source files.",
                            "retained_files": self._retained_original_files(basis, reference["reference_ref"]),
                        })
                page = self.workspaces.server_files.read(reference["source"], path="",
                    observation_ref=details["observation_ref"], offset=offset, max_bytes=limit)
                return {**page, "content": material_bytes(page)}
            return self.read_workspace(basis, source, offset, limit)
        page = self._owner.read_asset_content_page(source["binding"]["version_ref"], offset=offset, limit=limit)
        content = page.get("text")
        if isinstance(content, str):
            content = base64.b64decode(content) if page.get("encoding") == "base64" else content.encode("utf-8")
        elif "content_base64" in page:
            content = base64.b64decode(page["content_base64"])
        elif "content" in page:
            content = page["content"]
            if isinstance(content, str):
                content = content.encode("utf-8")
        return {**page, "content": content}

    @staticmethod
    def _retained_original_files(basis, reference_ref):
        return [{"material_key": item["material_key"], "relative_path": item["relative_path"],
            "binding": item["binding"], "reader": {"operation": "research_memory.content.read",
                "source_ref": item["binding"]["version_ref"], "version_ref": item["binding"]["version_ref"]}}
            for item in basis["sources"] if item["binding"] is not None
            and item.get("source", {}).get("kind") == "original_file"
            and item["source"]["reference_ref"] == reference_ref]

    def source_views(self, basis):
        views = []
        for source in basis["sources"]:
            binding = source["binding"]
            reader = ({"operation": "research_memory.content.read", "source_ref": binding["version_ref"], "version_ref": binding["version_ref"]}
                if binding is not None else {"operation": "research_memory.creation_basis.read", "basis_ref": basis["basis_ref"],
                    "expected_basis_hash": basis["basis_hash"], "view": "source", "material_key": source["material_key"]})
            view = {**source, "reader": reader}
            reference = source.get("reference", {})
            if binding is None and reference.get("source", {}).get("kind") == "directory":
                view.update(reader=None, read_status="directory_reference",
                    retained_files=self._retained_original_files(basis, reference["reference_ref"]))
            if basis.get("input_identity") is not None:
                view["coverage"] = {**source["coverage"], "read_ranges": [
                    self.citation_view(basis, item) for item in source["coverage"]["read_ranges"]]}
            views.append(view)
        return views

    def citation_view(self, basis, citation):
        item = next((item for item in basis["input_identity"]["consumed"] if item["witness_ref"] == citation["witness_ref"]), None)
        provenance = {"kind": "current_operation"}
        if item is None:
            inherited = next((item for item in basis.get("inherited_evidence", [])
                if item["witness"]["witness_ref"] == citation["witness_ref"]), None)
            if inherited is not None:
                item = inherited["witness"]
                provenance = {key: value for key, value in inherited.items() if key != "witness"}
            else:
                references = {
                    entry["reference_ref"]: entry
                    for entry in basis.get("material_references", {}).get("references", [])
                }
                host_ref = _resolve_host_reference_ref(citation["witness_ref"], references)
                if host_ref is not None:
                    source = references[host_ref]["source"]
                    return {
                        "witness_ref": citation["witness_ref"],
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
        if basis.get("input_identity") is None:
            return basis["understanding"]
        return {**basis["understanding"], "applicability": basis.get("applicability"),
            "inherited_literature": basis.get("inherited_literature", []), **{field: [{**statement, "sources": [
            self.citation_view(basis, citation) for citation in statement["sources"]]}
            for statement in basis["understanding"][field]] for field in UNDERSTANDING_FIELDS}}

    def project(self, basis, literature, binding):
        self.require_current(basis)
        payload = {"basis": self.reference(basis), "literature": literature}
        documents = {"basis.json": canonical_json({**self.reference(basis), "input_identity": basis.get("input_identity"),
            "reader": {"operation": "research_memory.creation_basis.read", "basis_ref": basis["basis_ref"],
                "expected_basis_hash": basis["basis_hash"], "view": "understanding"}}).encode(),
            "understanding.json": canonical_json(basis["understanding"]).encode(),
            "sources.json": canonical_json(self.source_views(basis)).encode()}
        if basis.get("applicability") is not None:
            documents["applicability.json"] = canonical_json(basis["applicability"]).encode()
        if basis.get("inherited_literature"):
            documents["inherited-literature.json"] = canonical_json([{
                **item, "evidence": self._owner.read_literature_proposal_evidence(item["snapshot"]["snapshot_ref"]),
                "reader": {"operation": "research_memory.content.read", "source_ref": item["snapshot"]["snapshot_ref"],
                    "version_ref": item["snapshot"]["snapshot_ref"]}} for item in basis["inherited_literature"]]).encode()
        if literature is not None:
            documents["literature.json"] = canonical_json(literature).encode()
            snapshot_ref = literature["source_snapshot"]["snapshot_ref"]
            metadata = self._owner.read_literature_snapshot_metadata(snapshot_ref)
            documents["papers.json"] = canonical_json(metadata.get("papers_ledger") or metadata["papers"]).encode()
            documents["literature-reader.json"] = canonical_json({"operation": "research_memory.content.read",
                "source_ref": snapshot_ref, "version_ref": snapshot_ref}).encode()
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


def read_creation_basis(memory, runtime, collaboration, context, arguments):
    try:
        basis = memory.creation_bases.query(arguments["basis_ref"], arguments["expected_basis_hash"])
        exact_request_basis = None
        if context.phase == "creation_materials":
            operation = collaboration._creation_material_operation(context)
            operation.authorize(context)
            work = getattr(operation, "work", None)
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
                    exact_request_basis = request.scope.get("creation_basis")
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
                    "path": ["material_key"], "message": "material_key is required for view=source.",
                    "correction": "Use a material_key from this basis's sources.",
                })
            page = memory.creation_bases.read_source(basis, arguments["material_key"], arguments.get("offset", 0), min(int(arguments.get("limit", 8192)), 65536))
            content = page.pop("content")
            if isinstance(content, bytes):
                try:
                    page["text"] = content.decode("utf-8")
                except UnicodeDecodeError:
                    page["content_base64"] = base64.b64encode(content).decode()
            # Preserve "entries" for directory listings; default to raw "bytes" for file byte windows.
            return {"offset_unit": "bytes", **page, "basis_ref": basis["basis_ref"], "basis_hash": basis["basis_hash"]}
        if arguments["view"] == "literature":
            relation = memory.creation_bases._literature_relations(basis).get(arguments.get("snapshot_ref"))
            if relation is None:
                raise OwnerConflict("creation_literature_unbound")
            snapshot = relation["snapshot"]
            if memory.query_literature_snapshot(snapshot["snapshot_ref"]).snapshot_hash != snapshot["snapshot_hash"]:
                raise OwnerConflict("creation_literature_unbound")
            page = memory.read_literature_content_page(snapshot["snapshot_ref"],
                entry_path=arguments.get("entry_path"), offset=arguments.get("offset", 0), limit=min(int(arguments.get("limit", 8192)), 65536))
            # Preserve page offset_unit if supplied (e.g. "utf8_bytes" or "bytes"); default to raw "bytes".
            return {"offset_unit": "bytes", **page, "snapshot": snapshot, "original_basis": relation["original_basis"]}
        value = {"understanding": memory.creation_bases.understanding_view(basis), "sources": memory.creation_bases.source_views(basis),
            "corrections": basis["corrections"], "search_assessment": basis["search_assessment"],
            "literature_snapshot": basis["literature_snapshot"], "predecessor": basis["predecessor"],
            "applicability": basis.get("applicability"), "inherited_literature": basis.get("inherited_literature", []),
            "prepared_understanding": (None if basis["predecessor"] is None else memory.creation_bases.query(
                basis["predecessor"]["basis_ref"], basis["predecessor"]["basis_hash"])["understanding"])}
        return {**context_read_page(value, path=[], offset=arguments.get("offset", 0), limit=min(arguments.get("limit", 8192), 16384)),
            "basis_ref": basis["basis_ref"], "basis_hash": basis["basis_hash"]}
    except (OwnerConflict, ContextReadError) as error:
        raise SemanticMcpError(error.code, error.details) from error
    except KeyError as error:
        raise SemanticMcpError("creation_basis_unbound") from error


def creation_basis_operations(memory, runtime, collaboration):
    def read(context, arguments):
        return read_creation_basis(memory, runtime, collaboration, context, arguments)
    return (SemanticOperation(semantic_operation_id="research_memory.creation_basis.read", owning_module="research_memory",
        description="Read the exact authorized existing-work basis, source or prior literature. Companion may pass source_quest_ref for another currently HC-authorized Quest. Applicability distinguishes retained claims, changed scope and unresolved creation limits. Protected reassessment can read only its exact historical predecessor. DeepFetch can read its bound basis and exact prior snapshots with view=literature and snapshot_ref; reuse never creates a new run or snapshot binding. Unselected or linked historical bytes may be unavailable. Imported work retains external provenance.",
        input_schema={"type": "object", "additionalProperties": False, "properties": {
            "source_quest_ref": {"type": "string", "minLength": 1, "maxLength": 256},
            "basis_ref": {"type": "string", "minLength": 1}, "expected_basis_hash": {"type": "string", "minLength": 64, "maxLength": 64},
            "view": {"type": "string", "enum": ["understanding", "source", "literature"]}, "material_key": {"type": "string"},
            "snapshot_ref": {"type": "string", "minLength": 1}, "entry_path": {"type": "string", "minLength": 1},
            "offset": {"type": "integer", "minimum": 0}, "limit": {"type": "integer", "minimum": 1, "maximum": 65536}},
            "required": ["basis_ref", "expected_basis_hash", "view"]}, output_schema={"type": "object"}, handler=read),)
