"""One final AR -> RM -> RG boundary for a root-owned Target lifecycle.

The Target root may edit, train, inspect, and retry freely inside one native
Session.  This module sees none of those internal steps.  It consumes only the
root's final closed handoff, freezes the Owner-resolved workspace bytes once,
and makes every downstream acceptance idempotent.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import stat
import time
import unicodedata
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, Protocol, cast

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from meta_research.bundle_protocol import (
    TargetWorkHandle,
    projection_plain_value,
)
from meta_research.target_execution_contract import (
    IMPLEMENTATION_IGNORE_COMPONENTS,
    TargetMetricValue,
    validate_retained_artifacts_declaration,
    validate_target_result_draft_core,
    validate_target_result_tree,
)
from meta_research.database import Database, raise_for_sqlite_integrity_error
from meta_research.errors import DomainRejected
from meta_research.owners.asset_lifecycle import assert_asset_payload_usable
from meta_research.research_notes import (
    FINAL_STATEMENT_PATH, research_note_metadata, research_note_metadata_from_path,
)
from meta_research.query_timing import measured_owner_operation
from meta_research.feed import DurableFeed
from meta_research.formal_run_bindings import SELECTION_MANIFEST_SCHEMA
from meta_research.owners.common import (
    AcceptanceReceipt,
    AcceptedAssetBinding,
    OwnerConflict,
    canonical_hash,
    canonical_json,
    new_ref,
    short_ref_from_hash,
)
from meta_research.owners.research_memory import (
    MAX_ASSET_BYTES,
    AssetExportDescription,
    AssetIntakeRequest,
)
from meta_research.owners.agent_runtime_harness import (
    TargetRootCompletionEvidence,
)
from meta_research.owners.target_root_lifecycle import (
    AcceptedTargetRootCompletion,
    AcceptedTargetRootCompletionRejection,
    SQLiteTargetRootLifecycleAuthority,
)
from meta_research.owners.target_run_runtime import (
    FrozenTargetCommitInput,
    FrozenTargetCommitInputArtifact,
)
from meta_research.target_implementation_bundle import (
    TargetImplementationBundleError,
    validate_bundle_relative_path,
)
from meta_research.target_run_runtime_contract import (
    TARGET_COMPLETION_ARTIFACT_ROLES,
    TargetCompletionArtifact,
    TargetCompletionHandoff,
    validate_target_completion_handoff,
)


TARGET_ROOT_RESULT_DOCUMENT_FIELDS = frozenset(
    {"metrics"}
)
RM_TARGET_ROOT_COMPLETION_MANIFEST_RECEIPT_KIND = (
    "target_root_completion_manifest_accepted"
)
TARGET_ROOT_RG_PENDING_CODE = "target_root_graph_acceptance_unavailable"
# Small files use bounded inline custody; directories use native streamed capture.
TARGET_ROOT_INLINE_ARTIFACT_BYTES = 64 * 1024
TARGET_ROOT_MAX_RESULT_DOCUMENT_BYTES = 256 * 1024

_SYSTEM_TARGET_COMPLETION_REQUIRED_ARTIFACTS = (
    ("implementation", "implementation"),
    ("result", "outputs/result.json"),
)
_SYSTEM_TARGET_COMPLETION_OPTIONAL_ARTIFACTS = (
    ("data", "outputs/data"),
    ("checkpoint", "outputs/checkpoints"),
    ("analysis", "outputs/analysis"),
    ("environment", "outputs/environments"),
    ("literature", "outputs/literature"),
    ("log", "logs"),
)


class DeclaredCandidateIssue(OwnerConflict):
    """A correction of the candidate declaration, never a host failure."""

    def __init__(self, code, field='$', value=None, detail=None):
        super().__init__(code)
        self.feedback = (f"{field} ({type(value).__name__})={repr(value)[:512]}: {detail or code}. "
                         "Preserve the completed research; correct this declaration and finish "
                         "another normal turn in the same root.")[:4096]


@dataclass(frozen=True, slots=True)
class DeclaredCandidate:
    handoff: TargetCompletionHandoff
    capture_plan: _ResultCapturePlan


@dataclass(frozen=True, slots=True)
class InvalidDeclaredCandidate:
    handoff: TargetCompletionHandoff
    issue: DeclaredCandidateIssue

@dataclass(frozen=True, slots=True)
class TargetRootResultDocument:
    content_hash: str
    domain_fields: dict[str, object] = field(default_factory=dict)
    metrics: dict[str, TargetMetricValue] | None = None

    @property
    def is_semantic_barrier(self) -> bool:
        return isinstance(self.domain_fields.get("semantic_barrier"), dict)

    @property
    def is_technical_blocker(self) -> bool:
        return isinstance(self.domain_fields.get("technical_blocker"), dict)

    @property
    def barrier_kind(self) -> str | None:
        if self.is_semantic_barrier:
            return "semantic_barrier"
        if self.is_technical_blocker:
            return "technical_blocker"
        return None

    def as_dict(self) -> dict[str, object]:
        return {
            **self.domain_fields,
            **({"metrics": self.metrics} if self.metrics is not None else {}),
        }


def _file_generation_tuple(info: os.stat_result) -> tuple[int, int, int, int]:
    return (
        int(info.st_dev),
        int(info.st_ino),
        int(info.st_size),
        int(info.st_mtime_ns),
    )


@dataclass(frozen=True, slots=True)
class _ResultCapturePlan:
    """Invocation-local plan, bound to the one safely read immutable result."""

    handoff: TargetCompletionHandoff
    result: TargetRootResultDocument
    raw: bytes
    raw_hash: str
    physical: tuple[TargetCompletionArtifact, ...]
    result_file_generation: tuple[int, int, int, int] | None = None


@dataclass(frozen=True, slots=True)
class TargetRootCompletionManifestEntry:
    ordinal: int
    role: str
    declared_relative_path: str
    artifact_kind: str
    media_type: str
    byte_count: int
    content_hash: str
    tree_hash: str
    binding: AcceptedAssetBinding
    research_note: dict[str, object] | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "ordinal": self.ordinal,
            "role": self.role,
            "declared_relative_path": self.declared_relative_path,
            "artifact_kind": self.artifact_kind,
            "media_type": self.media_type,
            "byte_count": self.byte_count,
            "content_hash": self.content_hash,
            "tree_hash": self.tree_hash,
            "binding": self.binding.as_dict(),
            **({"research_note": self.research_note} if self.research_note is not None else {}),
        }


@dataclass(frozen=True, slots=True)
class AcceptedTargetRootCompletionManifest:
    manifest_ref: str
    completion_ref: str
    target_ref: str
    target_run_ref: str
    workspace_ref: str
    implementation_revision_ref: str
    implementation_tree_hash: str
    result_document_path: str
    result_document: TargetRootResultDocument
    result_document_hash: str
    artifact_snapshot_hash: str
    entries: tuple[TargetRootCompletionManifestEntry, ...]
    payload_hash: str
    receipt: AcceptanceReceipt
    accepted_at: float
    schema_ref: str = SELECTION_MANIFEST_SCHEMA
    selections: tuple[dict[str, object], ...] = ()


@dataclass(frozen=True, slots=True)
class TargetRootGraphAcceptance:
    """Minimal RG response; the RG adapter remains the TargetCommit authority."""

    target_ref: str
    target_run_ref: str
    target_commit_ref: str
    receipt: AcceptanceReceipt


@dataclass(frozen=True, slots=True)
class TargetRootOwnerRejection:
    """Recoverable RM/RG response for one immutable completion generation."""

    issuer: Literal["research_memory", "research_graph"]
    rejection_ref: str
    code: str
    feedback: str
    receipt: AcceptanceReceipt


@dataclass(frozen=True, slots=True)
class TargetRootFinalizationResult:
    status: Literal["rm_accepted", "revision_required", "completed", "semantic_barrier"]
    target_ref: str
    target_run_ref: str
    completion_ref: str
    manifest_ref: str | None
    target_commit_ref: str | None
    pending_code: str | None
    completion_generation: int
    rejection_ref: str | None = None
    rejection_issuer: str | None = None
    rejection_feedback: str | None = None


class TargetRootWorkspaceResolver(Protocol):
    def target_workspace_path(self, workspace_ref: str) -> Path: ...

    def resolve_target_workspace(
        self,
        *,
        target_ref: str,
        target_run_ref: str,
        root_session_ref: str,
        attempt_ref: str,
        fence_ref: str,
    ) -> tuple[str, Path]: ...

    def query_target_workspace_quest_ref(self, handle: TargetWorkHandle) -> str: ...

    def target_input_commit_sources(self, handle: TargetWorkHandle) -> dict[str, tuple[str, ...]]: ...

    def materialize_target_workspace_inputs(
        self,
        *,
        handle: TargetWorkHandle,
        accepted_target_commit_inputs: tuple[FrozenTargetCommitInput, ...] = (),
    ) -> tuple[str, ...]: ...

    def verify_target_workspace_inputs(
        self,
        *,
        handle: TargetWorkHandle,
        accepted_target_commit_inputs: tuple[FrozenTargetCommitInput, ...] = (),
    ) -> None: ...

    def resolve_generic_target_commit_input(
        self, transition: object
    ) -> FrozenTargetCommitInput | None: ...


class TargetRootCompletionEvidenceReader(Protocol):
    def verify_target_root_completion_evidence(
        self,
        *,
        handle: TargetWorkHandle,
        evidence: TargetRootCompletionEvidence,
    ) -> str: ...


class TargetRootAssetMemory(Protocol):
    def query_asset_lifecycle(self, asset_ref: str) -> dict[str, object]: ...

    def query_asset_intake_by_idempotency_key(
        self, idempotency_key: str, request: AssetIntakeRequest,
    ) -> object | None: ...

    def submit_asset_intake(
        self,
        request: AssetIntakeRequest,
        *,
        idempotency_key: str,
        operation_namespace: str | None = None,
    ) -> object: ...

    def retry_asset_intake_after_resume(
        self, request: AssetIntakeRequest, *, idempotency_key: str,
    ) -> object: ...

    def verify_asset_binding(self, **values: object) -> None: ...

    def verify_asset_projection_binding(self, **values: object) -> None: ...

    def materialize_asset(self, memory_ref: str) -> object: ...

    def describe_asset_export(self, memory_ref: str) -> object: ...

    def export_asset(self, memory_ref: str, destination: Path) -> object: ...


class TargetMeasurementAuthorityReader(Protocol):
    def query_target_measurement_domain_authority(
        self, target_ref: str
    ) -> object | None: ...


class TargetRootGraphFinalizationAuthority(Protocol):
    def query_target_commits_for_quest(
        self, quest_ref: str, *, target_commit_refs: tuple[str, ...] | None = None
    ) -> tuple[object, ...]: ...

    def query_target_frontier_commit_transition(
        self, target_ref: str
    ) -> object | None: ...

    def accept_target_commit_from_root_completion(
        self,
        *,
        completion: AcceptedTargetRootCompletion,
        manifest: AcceptedTargetRootCompletionManifest,
        result_document: TargetRootResultDocument,
        idempotency_key: str,
    ) -> TargetRootGraphAcceptance | TargetRootOwnerRejection: ...


@dataclass(frozen=True, slots=True)
class _FrozenArtifact:
    ordinal: int
    role: str
    declared_relative_path: str
    artifact_kind: str
    media_type: str
    content: bytes | None
    content_hash: str
    tree_hash: str
    source_path: Path | None = None
    source_byte_count: int = 0
    tree_entries: tuple[dict[str, object], ...] = ()
    tree_directories: tuple[str, ...] = ()

    @property
    def byte_count(self) -> int:
        return len(self.content) if self.content is not None else self.source_byte_count

    def snapshot_value(self) -> dict[str, object]:
        return {
            "ordinal": self.ordinal,
            "role": self.role,
            "declared_relative_path": self.declared_relative_path,
            "artifact_kind": self.artifact_kind,
            "media_type": self.media_type,
            "byte_count": self.byte_count,
            "content_hash": self.content_hash,
            "tree_hash": self.tree_hash,
        }


@dataclass(frozen=True, slots=True)
class _FrozenWorkspace:
    workspace_ref: str
    artifacts: tuple[_FrozenArtifact, ...]
    implementation_revision_ref: str
    implementation_tree_hash: str
    result_document: TargetRootResultDocument
    result_document_hash: str
    artifact_snapshot_hash: str
    selections: tuple[dict[str, object], ...] = ()
    schema_ref: str = SELECTION_MANIFEST_SCHEMA


@dataclass(frozen=True, slots=True)
class _CompletionCustody:
    handle: TargetWorkHandle
    evidence_content_hash: str


@dataclass(frozen=True, slots=True)
class _PinnedWorkspaceRoot:
    workspace_ref: str
    path: Path
    descriptor: int


def _artifact_intake_key(completion, artifact) -> str:
    return "target-root-artifact:" + canonical_hash({
        "completion_ref": completion.completion_ref, **artifact.snapshot_value(),
    })


def _artifact_intake_request(completion, artifact, predecessor, *, change=None):
    return AssetIntakeRequest(
        source_kind="local_path" if artifact.source_path is not None else "file",
        custody_mode="managed",
        display_name=f"target-root-artifact-{artifact.ordinal:04d}",
        media_type=artifact.media_type,
        content=artifact.content,
        source_locator=str(artifact.source_path) if artifact.source_path else None,
        asset_ref=predecessor.asset_ref if predecessor else None,
        change=change,
        provenance={
            "schema_ref": "meta-research/target-root-artifact-provenance/v1",
            "completion_ref": completion.completion_ref,
            "target_ref": completion.handle.target_ref,
            "target_run_ref": completion.handle.target_run_ref,
            **artifact.snapshot_value(),
            **({"predecessor_version_ref": predecessor.version_ref} if predecessor else {}),
        },
    )


class SQLiteTargetRootCompletionMemoryAuthority:
    """RM accepts only the bytes already covered by one AR completion."""

    def __init__(
        self,
        database: Database,
        feed: DurableFeed,
        asset_memory: TargetRootAssetMemory,
        lifecycle: SQLiteTargetRootLifecycleAuthority,
        *, recovery_graph=None, recovery_controls=None,
    ) -> None:
        self._database = database
        self._feed = feed
        self._asset_memory = asset_memory
        self._lifecycle = lifecycle
        self._recovery_graph = recovery_graph
        self._recovery_controls = recovery_controls

    def query_asset_intake_recovery(self, request: dict[str, object], *, failed_at: float):
        """Resolve recovery through the actual AR, RG and AE authorities."""
        if self._recovery_graph is None or self._recovery_controls is None:
            return None
        provenance = request.get("provenance")
        if not isinstance(provenance, dict) or provenance.get("schema_ref") != (
            "meta-research/target-root-artifact-provenance/v1"
        ):
            return None
        completion = self._lifecycle.query_completion_by_ref(provenance.get("completion_ref"))
        if completion is None or (
            self._lifecycle.query_completion(completion.handle.target_ref) != completion
            or self._lifecycle.query_completion_rejection(completion.completion_ref) is not None
            or provenance.get("target_ref") != completion.handle.target_ref
            or provenance.get("target_run_ref") != completion.handle.target_run_ref
        ):
            raise OwnerConflict("asset_intake_recovery_scope_invalid")
        authority = self._recovery_graph.query_target_measurement_domain_authority(
            completion.handle.target_ref
        )
        if authority is None:
            raise OwnerConflict("asset_intake_recovery_scope_invalid")
        recovery = self._recovery_controls.query_completed_resume_after(
            stage_request_ref=authority.stage_request_ref, failed_at=failed_at,
        )
        if recovery is None:
            return None
        return {**recovery, "completion_ref": completion.completion_ref,
                "target_run_ref": completion.handle.target_run_ref}

    def query_research_notes_for_target(self, target_ref: str):
        from meta_research.research_notes import query_target_research_notes
        return query_target_research_notes(self._database, self._asset_memory, target_ref)

    def accept(
        self,
        *,
        completion: AcceptedTargetRootCompletion,
        frozen: _FrozenWorkspace,
    ) -> AcceptedTargetRootCompletionManifest:
        current = self._lifecycle.query_completion(completion.handle.target_ref)
        if current != completion or (
            completion.candidate_rejection_code is not None
            or completion.candidate_rejection_feedback is not None
            or completion.implementation_revision_ref is None
            or completion.implementation_tree_hash is None
            or completion.result_document_hash is None
            or completion.artifact_snapshot_hash is None
            or completion.workspace_ref != frozen.workspace_ref
            or completion.implementation_revision_ref
            != frozen.implementation_revision_ref
            or completion.implementation_tree_hash
            != frozen.implementation_tree_hash
            or completion.result_document_hash != frozen.result_document_hash
            or completion.artifact_snapshot_hash != frozen.artifact_snapshot_hash
        ):
            raise OwnerConflict("target_root_rm_completion_binding_invalid")

        result_artifacts = tuple(
            artifact for artifact in frozen.artifacts
            if artifact.role == "result"
            and artifact.declared_relative_path == completion.handoff.result_document_path
        )
        if (len(result_artifacts) != 1
                or result_artifacts[0].artifact_kind != "file"
                or type(result_artifacts[0].content) is not bytes):
            raise OwnerConflict("target_root_result_document_invalid")
        result_artifact = result_artifacts[0]
        result_document, result_canonical = _parse_result_document_bytes(result_artifact.content)
        if (result_document != frozen.result_document
                or result_document.content_hash != completion.result_document_hash
                or hashlib.sha256(result_artifact.content).hexdigest()
                != result_artifact.content_hash):
            raise OwnerConflict("target_root_result_document_invalid")

        entries: list[TargetRootCompletionManifestEntry] = []
        for artifact in frozen.artifacts:
            predecessor = self._research_note_predecessor(completion, artifact)
            intake_key = _artifact_intake_key(completion, artifact)
            try:
                if predecessor is not None and predecessor.content_hash == artifact.content_hash:
                    binding = predecessor
                else:
                    change = None
                    if predecessor is not None:
                        history = self._asset_memory.query_asset_lifecycle(predecessor.asset_ref)
                        # Bind the request to the predecessor's acceptance, not the
                        # mutable head: an earlier artifact may already have been
                        # retained when this completion is retried after a failure.
                        revision = next((item["revision"] for item in history["changes"]
                                         if item["version_ref"] == predecessor.version_ref
                                         and item["kind"] != "retirement"), 0)
                        change = {
                            "kind": "substantive_change",
                            "predecessor_version_ref": predecessor.version_ref,
                            "expected_revision": revision,
                            "explanation": (
                                f"Target root revised {artifact.declared_relative_path} "
                                f"in completion {completion.completion_ref}: {completion.handoff.summary}"
                            ),
                        }
                    request = _artifact_intake_request(
                        completion, artifact, predecessor, change=change,
                    )
                    intake = self._asset_memory.submit_asset_intake(
                        request, idempotency_key=intake_key,
                    )
                    if (getattr(intake, "status", None) == "failed"
                            and getattr(intake, "failure_code", None) == "asset_intake_retry_exhausted"):
                        intake = self._asset_memory.retry_asset_intake_after_resume(
                            request, idempotency_key=intake_key,
                        )
                        if (getattr(intake, "status", None) == "failed"
                                and getattr(intake, "failure_code", None) == "asset_intake_retry_exhausted"):
                            # Storage recovery is an operator boundary, not a new
                            # scientific candidate for the root agent to recreate.
                            raise OwnerConflict("target_root_artifact_intake_unavailable")
                    asset = getattr(intake, "asset", None)
                    if getattr(intake, "status", None) == "failed":
                        raise OwnerConflict(getattr(intake, "failure_code", None)
                                            or "target_root_artifact_intake_unavailable")
                    if getattr(intake, "status", None) != "accepted" or asset is None:
                        raise OwnerConflict("target_root_artifact_intake_unavailable")
                    binding = asset.as_binding()
                self._verify_binding_hash(binding, expected_hash=artifact.content_hash)
            except OwnerConflict:
                raise
            except Exception as error:
                raise OwnerConflict(
                    "target_root_artifact_intake_unavailable"
                ) from error
            entries.append(
                TargetRootCompletionManifestEntry(
                    ordinal=artifact.ordinal,
                    role=artifact.role,
                    declared_relative_path=artifact.declared_relative_path,
                    artifact_kind=artifact.artifact_kind,
                    media_type=artifact.media_type,
                    byte_count=artifact.byte_count,
                    content_hash=artifact.content_hash,
                    tree_hash=artifact.tree_hash,
                    binding=binding,
                    research_note=research_note_metadata(
                        role=artifact.role,
                        declared_relative_path=artifact.declared_relative_path,
                        artifact_kind=artifact.artifact_kind,
                        content=artifact.content, tree_hash=artifact.tree_hash)
                        if artifact.content is not None else research_note_metadata_from_path(
                            role=artifact.role, declared_relative_path=artifact.declared_relative_path,
                            artifact_kind=artifact.artifact_kind, source_path=artifact.source_path,
                            tree_hash=artifact.tree_hash),
                )
            )

        frozen_entries = tuple(entries)
        entries_value = [entry.as_dict() for entry in frozen_entries]
        payload = {
            "completion_ref": completion.completion_ref,
            "target_ref": completion.handle.target_ref,
            "target_run_ref": completion.handle.target_run_ref,
            "workspace_ref": frozen.workspace_ref,
            "implementation_revision_ref": frozen.implementation_revision_ref,
            "implementation_tree_hash": frozen.implementation_tree_hash,
            "result_document_path": completion.handoff.result_document_path,
            "result_document": frozen.result_document.as_dict(),
            "result_document_hash": frozen.result_document_hash,
            "artifact_snapshot_hash": frozen.artifact_snapshot_hash,
            "entries": entries_value,
            "completion_receipt": completion.receipt.as_public_dict(),
        }
        if frozen.schema_ref != SELECTION_MANIFEST_SCHEMA:
            raise OwnerConflict('target_root_manifest_protocol_unsupported')
        payload['schema_ref'] = frozen.schema_ref
        payload['selections'] = [
            {**{key: value for key, value in selected.items() if key != 'capture_path'},
             'asset_binding': next(entry.binding.as_dict() for entry in frozen_entries
                 if entry.declared_relative_path == selected['capture_path'])}
            for selected in frozen.selections]
        payload_hash = canonical_hash(payload)
        request_hash = canonical_hash(
            {"command": "accept_target_root_completion_manifest", **payload}
        )
        idempotency_key = "target-root-manifest:" + canonical_hash(
            {
                "completion_ref": completion.completion_ref,
                "artifact_snapshot_hash": frozen.artifact_snapshot_hash,
            }
        )
        now = time.time()
        try:
            with self._database.fenced_write() as connection:
                completion_row = connection.execute(
                    text(
                        "SELECT payload_hash, receipt_ref, receipt_hash FROM "
                        "ar_target_root_completions WHERE completion_ref = "
                        ":completion_ref"
                    ),
                    {"completion_ref": completion.completion_ref},
                ).first()
                if completion_row is None or (
                    completion_row.payload_hash != completion.payload_hash
                    or completion_row.receipt_ref
                    != completion.receipt.receipt_ref
                    or completion_row.receipt_hash
                    != completion.receipt.payload_hash
                ):
                    raise OwnerConflict("target_root_rm_completion_binding_invalid")
                row = connection.execute(
                    text(
                        "SELECT * FROM rm_target_root_completion_manifests "
                        "WHERE idempotency_key = :key OR completion_ref = "
                        ":completion_ref"
                    ),
                    {
                        "key": idempotency_key,
                        "completion_ref": completion.completion_ref,
                    },
                ).first()
                if row is not None:
                    if row.request_hash != request_hash:
                        raise OwnerConflict("target_root_manifest_conflict")
                    manifest_ref = str(row.manifest_ref)
                else:
                    assert_asset_payload_usable(connection, payload)
                    manifest_ref = new_ref("target_root_manifest")
                    receipt = _receipt(
                        "research_memory",
                        RM_TARGET_ROOT_COMPLETION_MANIFEST_RECEIPT_KIND,
                        new_ref("rm_target_root_manifest_receipt"),
                        manifest_ref,
                        {
                            "manifest_ref": manifest_ref,
                            "payload_hash": payload_hash,
                            **payload,
                        },
                    )
                    connection.execute(
                        text(
                            "INSERT INTO rm_target_root_completion_manifests "
                            "(manifest_ref, completion_ref, target_ref, "
                            "target_run_ref, workspace_ref, "
                            "implementation_revision_ref, "
                            "implementation_tree_hash, result_document_path, "
                            "result_document_json, result_document_hash, "
                            "artifact_snapshot_hash, entries_json, entries_hash, "
                            "completion_receipt_ref, completion_receipt_hash, "
                            "payload_json, payload_hash, idempotency_key, "
                            "request_hash, receipt_ref, receipt_hash, accepted_at) "
                            "VALUES (:manifest_ref, :completion_ref, :target_ref, "
                            ":target_run_ref, :workspace_ref, "
                            ":implementation_revision_ref, "
                            ":implementation_tree_hash, :result_document_path, "
                            ":result_document_json, :result_document_hash, "
                            ":artifact_snapshot_hash, :entries_json, "
                            ":entries_hash, :completion_receipt_ref, "
                            ":completion_receipt_hash, :payload_json, "
                            ":payload_hash, :idempotency_key, :request_hash, "
                            ":receipt_ref, :receipt_hash, :accepted_at)"
                        ),
                        {
                            **payload,
                            "manifest_ref": manifest_ref,
                            "result_document_json": result_canonical.decode('utf-8'),
                            "entries_json": canonical_json(entries_value),
                            "entries_hash": canonical_hash(entries_value),
                            "completion_receipt_ref": (
                                completion.receipt.receipt_ref
                            ),
                            "completion_receipt_hash": (
                                completion.receipt.payload_hash
                            ),
                            "payload_json": canonical_json(payload),
                            "payload_hash": payload_hash,
                            "idempotency_key": idempotency_key,
                            "request_hash": request_hash,
                            "receipt_ref": receipt.receipt_ref,
                            "receipt_hash": receipt.payload_hash,
                            "accepted_at": now,
                        },
                    )
                    connection.execute(
                        text(
                            "UPDATE research_memory_state SET revision = "
                            "revision + 1, target_root_completion_manifest_count "
                            "= target_root_completion_manifest_count + 1 WHERE "
                            "singleton = 'owner'"
                        )
                    )
                    self._feed.record(
                        connection,
                        "research_memory.target_root_manifest_accepted",
                        {
                            "manifest_ref": manifest_ref,
                            "completion_ref": completion.completion_ref,
                            "target_ref": completion.handle.target_ref,
                            "receipt_ref": receipt.receipt_ref,
                        },
                    )
        except IntegrityError as error:
            raise_for_sqlite_integrity_error(
                error, unique_conflict_code="target_root_manifest_conflict"
            )
        accepted = self.query(manifest_ref)
        if accepted is None:
            raise OwnerConflict("target_root_manifest_integrity_invalid")
        return accepted

    def _research_note_predecessor(self, completion, artifact):
        """Version the same Target's explanation without changing old manifests."""
        if artifact.role != "analysis" or artifact.declared_relative_path not in {
            "outputs/analysis", "outputs/analysis/research-note.md", FINAL_STATEMENT_PATH,
        }:
            return None
        with self._database.read() as connection:
            row = connection.execute(text(
                "SELECT entries_json FROM rm_target_root_completion_manifests "
                "WHERE target_ref=:target_ref AND completion_ref != :completion_ref "
                "ORDER BY accepted_at DESC, rowid DESC LIMIT 1"),
                {"target_ref": completion.handle.target_ref,
                 "completion_ref": completion.completion_ref}).first()
        if row is None:
            return None
        for entry in json.loads(row.entries_json):
            if (entry.get("role") == artifact.role and
                entry.get("declared_relative_path") == artifact.declared_relative_path):
                return _entry_from_value(entry).binding
        return None

    def issue_candidate_rejection(self, completion: AcceptedTargetRootCompletion) -> TargetRootOwnerRejection:
        """Sign only the diagnostic already persisted in this immutable candidate."""
        current = self._lifecycle.query_completion_by_ref(completion.completion_ref)
        code, feedback = completion.candidate_rejection_code, completion.candidate_rejection_feedback
        if (current != completion or not isinstance(code, str) or not code
                or not isinstance(feedback, str) or not feedback or len(feedback) > 4096
                or any(value is not None for value in (
                    completion.implementation_revision_ref, completion.implementation_tree_hash,
                    completion.result_document_hash, completion.artifact_snapshot_hash))):
            raise OwnerConflict("target_root_completion_rejection_invalid")
        identity_hash = canonical_hash(
            {
                "schema_ref": (
                    "meta-research/rm-target-root-candidate-rejection/v1"
                ),
                "completion_ref": completion.completion_ref,
                "code": code,
                "feedback": feedback,
            }
        )
        rejection_ref = short_ref_from_hash("rm_target_root_rejection", identity_hash)
        return TargetRootOwnerRejection(
            issuer="research_memory",
            rejection_ref=rejection_ref,
            code=code,
            feedback=feedback,
            receipt=_receipt(
                "research_memory",
                "target_root_completion_rejected",
                short_ref_from_hash("rm_target_root_rejection_receipt", identity_hash),
                completion.completion_ref,
                {
                    "rejection_ref": rejection_ref,
                    "completion_ref": completion.completion_ref,
                    "code": code,
                    "feedback": feedback,
                },
            ),
        )

    def query_for_completion(
        self, completion_ref: str
    ) -> AcceptedTargetRootCompletionManifest | None:
        with self._database.read() as connection:
            rows = connection.execute(
                text(
                    "SELECT manifest_ref FROM "
                    "rm_target_root_completion_manifests WHERE "
                    "completion_ref = :completion_ref"
                ),
                {"completion_ref": completion_ref},
            ).all()
        if not rows:
            return None
        if len(rows) != 1:
            raise OwnerConflict("target_root_manifest_integrity_invalid")
        return self.query(str(rows[0].manifest_ref))

    def materialize_target_commit_input(
        self,
        *,
        target_commit_ref: str,
        manifest: AcceptedTargetRootCompletionManifest,
    ) -> FrozenTargetCommitInput:
        """Resolve exact custody descriptions without loading large outputs."""

        current = self.query(manifest.manifest_ref)
        if current != manifest or not target_commit_ref:
            raise OwnerConflict("target_root_upstream_input_invalid")
        artifacts: list[FrozenTargetCommitInputArtifact] = []
        for entry in current.entries:
            try:
                description = self._describe_manifest_entry(entry)
            except Exception as error:
                raise OwnerConflict("target_root_upstream_input_invalid") from error
            artifacts.append(
                FrozenTargetCommitInputArtifact(
                    ordinal=entry.ordinal,
                    role=entry.role,
                    declared_relative_path=entry.declared_relative_path,
                    artifact_kind=entry.artifact_kind,
                    media_type=entry.media_type,
                    version_ref=entry.binding.version_ref,
                    content_hash=entry.content_hash,
                    tree_hash=entry.tree_hash,
                    export_description=description,
                )
            )
        return FrozenTargetCommitInput(
            target_commit_ref=target_commit_ref,
            target_ref=current.target_ref,
            target_run_ref=current.target_run_ref,
            manifest_ref=current.manifest_ref,
            manifest_payload_hash=current.payload_hash,
            manifest_receipt_ref=current.receipt.receipt_ref,
            manifest_content=canonical_json(
                target_root_manifest_projection(current)
            ).encode("utf-8"),
            artifacts=tuple(artifacts),
        )

    def query(
        self, manifest_ref: str
    ) -> AcceptedTargetRootCompletionManifest | None:
        """Read the accepted ledger without reopening its artifact contents.

        The completion freeze and managed intake validate bytes before this
        receipt is issued. Delivery checks bytes while exporting; observation
        of accepted history must not repeat that work.
        """
        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT * FROM rm_target_root_completion_manifests WHERE "
                    "manifest_ref = :manifest_ref"
                ),
                {"manifest_ref": manifest_ref},
            ).first()
        if row is None:
            return None
        completion = self._lifecycle.query_completion_by_ref(
            str(row.completion_ref)
        )
        if completion is None or completion.completion_ref != row.completion_ref:
            raise OwnerConflict("target_root_manifest_integrity_invalid")
        try:
            entries_value = json.loads(row.entries_json)
            result_value = json.loads(row.result_document_json)
            payload_value = json.loads(row.payload_json)
            result_document, result_canonical = _parse_result_document_value(result_value)
            entries = tuple(
                _entry_from_value(value) for value in cast(list[object], entries_value)
            )
        except (TypeError, ValueError, json.JSONDecodeError) as error:
            raise OwnerConflict("target_root_manifest_integrity_invalid") from error
        if (
            type(entries_value) is not list
            or not entries
            or tuple(entry.ordinal for entry in entries) != tuple(range(len(entries)))
            or len({entry.declared_relative_path for entry in entries})
            != len(entries)
        ):
            raise OwnerConflict("target_root_manifest_integrity_invalid")
        for entry in entries:
            self._describe_manifest_entry(entry)
        entries_document = [entry.as_dict() for entry in entries]
        payload = {
            "completion_ref": completion.completion_ref,
            "target_ref": completion.handle.target_ref,
            "target_run_ref": completion.handle.target_run_ref,
            "workspace_ref": completion.workspace_ref,
            "implementation_revision_ref": completion.implementation_revision_ref,
            "implementation_tree_hash": completion.implementation_tree_hash,
            "result_document_path": completion.handoff.result_document_path,
            "result_document": result_document.as_dict(),
            "result_document_hash": completion.result_document_hash,
            "artifact_snapshot_hash": completion.artifact_snapshot_hash,
            "entries": entries_document,
            "completion_receipt": completion.receipt.as_public_dict(),
        }
        schema_ref = payload_value.get('schema_ref')
        selections = payload_value.get('selections')
        if schema_ref != SELECTION_MANIFEST_SCHEMA:
            raise OwnerConflict('target_root_manifest_protocol_unsupported')
        if not isinstance(selections, list) or not selections:
            raise OwnerConflict('target_root_manifest_integrity_invalid')
        _verify_manifest_selections(entries_document, selections)
        payload.update(schema_ref=schema_ref, selections=selections)
        payload_hash = canonical_hash(payload)
        request_hash = canonical_hash(
            {"command": "accept_target_root_completion_manifest", **payload}
        )
        idempotency_key = "target-root-manifest:" + canonical_hash(
            {
                "completion_ref": completion.completion_ref,
                "artifact_snapshot_hash": completion.artifact_snapshot_hash,
            }
        )
        receipt = _receipt(
            "research_memory",
            RM_TARGET_ROOT_COMPLETION_MANIFEST_RECEIPT_KIND,
            str(row.receipt_ref),
            str(row.manifest_ref),
            {
                "manifest_ref": row.manifest_ref,
                "payload_hash": payload_hash,
                **payload,
            },
        )
        if (
            row.target_run_ref != completion.handle.target_run_ref
            or row.workspace_ref != completion.workspace_ref
            or row.implementation_revision_ref
            != completion.implementation_revision_ref
            or row.implementation_tree_hash != completion.implementation_tree_hash
            or row.result_document_path != completion.handoff.result_document_path
            or result_canonical.decode('utf-8') != row.result_document_json
            or row.result_document_hash != completion.result_document_hash
            or result_document.content_hash != completion.result_document_hash
            or row.artifact_snapshot_hash != completion.artifact_snapshot_hash
            or canonical_json(entries_document) != row.entries_json
            or row.entries_hash != canonical_hash(entries_document)
            or row.completion_receipt_ref != completion.receipt.receipt_ref
            or row.completion_receipt_hash != completion.receipt.payload_hash
            or payload_value != payload
            or row.payload_json != canonical_json(payload)
            or row.payload_hash != payload_hash
            or row.idempotency_key != idempotency_key
            or row.request_hash != request_hash
            or row.receipt_hash != receipt.payload_hash
        ):
            raise OwnerConflict("target_root_manifest_integrity_invalid")
        result_entries = tuple(
            entry
            for entry in entries
            if entry.declared_relative_path
            == completion.handoff.result_document_path
            and entry.role == "result"
        )
        if len(result_entries) != 1 or result_entries[0].artifact_kind != "file":
            raise OwnerConflict("target_root_manifest_integrity_invalid")
        return AcceptedTargetRootCompletionManifest(
            manifest_ref=str(row.manifest_ref),
            completion_ref=completion.completion_ref,
            target_ref=completion.handle.target_ref,
            target_run_ref=completion.handle.target_run_ref,
            workspace_ref=completion.workspace_ref,
            implementation_revision_ref=completion.implementation_revision_ref,
            implementation_tree_hash=completion.implementation_tree_hash,
            result_document_path=completion.handoff.result_document_path,
            result_document=result_document,
            result_document_hash=completion.result_document_hash,
            artifact_snapshot_hash=completion.artifact_snapshot_hash,
            entries=entries,
            payload_hash=payload_hash,
            receipt=receipt,
            accepted_at=float(row.accepted_at),
            schema_ref=schema_ref, selections=tuple(selections),
        )

    def _describe_manifest_entry(
        self, entry: TargetRootCompletionManifestEntry,
    ) -> AssetExportDescription:
        """Match exact metadata for the current native custody protocol."""
        self._verify_binding_hash(entry.binding, expected_hash=entry.content_hash)
        description = self._asset_memory.describe_asset_export(entry.binding.version_ref)
        if (description.memory_ref != entry.binding.version_ref
                or description.kind != entry.artifact_kind
                or description.content_hash != entry.content_hash
                or description.manifest_hash != entry.binding.manifest_hash
                or description.byte_count != entry.byte_count
                or entry.tree_hash != entry.content_hash):
            raise OwnerConflict("target_root_manifest_integrity_invalid")
        if entry.research_note is not None:
            note = entry.research_note
            source_path = note.get("entry_path")
            source = (
                next(iter(description.entries), None)
                if description.kind == "file" and source_path is None
                else next((item for item in description.entries if item.path == source_path), None)
            )
            if (source is None or entry.role != "analysis"
                    or note.get("source_bytes_sha256") != source.sha256
                    or note.get("source_utf8_bytes") != source.size):
                raise OwnerConflict("target_root_manifest_integrity_invalid")
            if "note_only" in note:
                note_only = (description.kind == "file" and source_path is None
                             or description.kind == "directory"
                             and len(description.entries) == 1
                             and description.entries[0].path == source_path)
                if type(note["note_only"]) is not bool or note["note_only"] != note_only:
                    raise OwnerConflict("target_root_manifest_integrity_invalid")
            if "other_content_bytes" in note:
                other_content_bytes = sum(item.size for item in description.entries
                                          if item.path != source_path)
                if (description.kind != "directory"
                        or type(note["other_content_bytes"]) is not int
                        or note["other_content_bytes"] != other_content_bytes):
                    raise OwnerConflict("target_root_manifest_integrity_invalid")
        return description

    def _verify_binding(
        self, binding: AcceptedAssetBinding, *, expected: object
    ) -> None:
        if type(binding) is not AcceptedAssetBinding or type(expected) is not bytes:
            raise OwnerConflict("target_root_artifact_integrity_invalid")
        self._asset_memory.verify_asset_binding(
            asset_ref=binding.asset_ref,
            version_ref=binding.version_ref,
            content_hash=binding.content_hash,
            manifest_hash=binding.manifest_hash,
            receipt=binding.receipt,
        )
        if hashlib.sha256(expected).hexdigest() != binding.content_hash:
            raise OwnerConflict("target_root_artifact_integrity_invalid")

    def _verify_binding_hash(self, binding: AcceptedAssetBinding, *, expected_hash: str) -> None:
        if type(binding) is not AcceptedAssetBinding or binding.content_hash != expected_hash:
            raise OwnerConflict("target_root_artifact_integrity_invalid")
        self._asset_memory.verify_asset_projection_binding(
            asset_ref=binding.asset_ref, version_ref=binding.version_ref,
            content_hash=binding.content_hash, manifest_hash=binding.manifest_hash,
            receipt=binding.receipt,
        )


class TargetRunFinalizer:
    """Deep, replayable finalization API used by the light daemon."""

    def __init__(
        self,
        *,
        lifecycle: SQLiteTargetRootLifecycleAuthority,
        memory: SQLiteTargetRootCompletionMemoryAuthority,
        workspace_resolver: TargetRootWorkspaceResolver,
        evidence_reader: TargetRootCompletionEvidenceReader,
        measurement_authority: TargetMeasurementAuthorityReader | None = None,
        graph_authority: TargetRootGraphFinalizationAuthority | None = None,
    ) -> None:
        self._lifecycle = lifecycle
        self._memory = memory
        self._workspace_resolver = workspace_resolver
        self._evidence_reader = evidence_reader
        self._measurement_authority = measurement_authority
        self._graph_authority = graph_authority

    def materialize_inputs(self, *, handle: TargetWorkHandle) -> tuple[str, ...]:
        """Project issuer-owned inputs into the root workspace before startup."""

        accepted = self._resolve_target_commit_inputs(handle)
        return self._workspace_resolver.materialize_target_workspace_inputs(
            handle=handle,
            accepted_target_commit_inputs=accepted,
        )

    @measured_owner_operation("target_root_finalization")
    def finalize(
        self,
        *,
        handle: TargetWorkHandle,
        evidence: TargetRootCompletionEvidence,
    ) -> TargetRootFinalizationResult:
        """Freeze once, then idempotently advance the sole RM/RG handoff."""

        _validate_evidence(evidence, handle=handle)
        try:
            evidence_content_hash = (
                self._evidence_reader.verify_target_root_completion_evidence(
                    handle=handle,
                    evidence=evidence,
                )
            )
        except (OwnerConflict, DomainRejected):
            raise
        except Exception as error:
            raise OwnerConflict("target_root_completion_evidence_invalid") from error
        if (
            type(evidence_content_hash) is not str
            or len(evidence_content_hash) != 64
        ):
            raise OwnerConflict("target_root_completion_evidence_invalid")

        latest = self._lifecycle.query_completion(handle.target_ref)
        completion = None
        manifest = None
        handoff: TargetCompletionHandoff | None = None
        capture_plan: _ResultCapturePlan | None = None
        pinned_workspace: _PinnedWorkspaceRoot | None = None
        if latest is not None:
            rejection = self._lifecycle.query_completion_rejection(
                latest.completion_ref
            )
            matches_latest = (
                latest.handle == handle
                and latest.harness_operation_ref == evidence.operation_ref
                and latest.evidence_ref == evidence.evidence_ref
                and latest.evidence_content_hash == evidence_content_hash
                and latest.workspace_ref == evidence.workspace_ref
            )
            if matches_latest:
                completion = latest
                handoff = latest.handoff
                if rejection is not None:
                    return self._revision_result(rejection)
                if completion.candidate_rejection_code is not None:
                    owner_rejection = self._memory.issue_candidate_rejection(
                        completion
                    )
                    recorded = self._record_rejection(
                        completion=completion,
                        manifest_ref=None,
                        rejection=owner_rejection,
                    )
                    return self._revision_result(recorded)
                manifest = self._memory.query_for_completion(
                    completion.completion_ref
                )
                if manifest is not None:
                    # Acceptance may have committed before cleanup was interrupted.
                    workspace = self._workspace_resolver.target_workspace_path(completion.workspace_ref)
                    _remove_frozen_source_root(_frozen_sources_root(workspace.parent, completion))
            elif rejection is None:
                raise OwnerConflict("target_root_completion_conflict")

        # The Harness verifier proves the provider/process tree is drained.
        # Before accepting a new snapshot (including an AR-only retry), check
        # exact input custody and bytes. An exact completion with an accepted
        # RM manifest already passed this boundary; its immutable snapshot is
        # authoritative for replay, independent of later workspace changes.
        if manifest is None and (
            handle.accepted_input_target_commit_refs
            or handle.accepted_input_asset_proofs
        ):
            accepted_inputs = self._resolve_target_commit_inputs(handle)
            self._workspace_resolver.verify_target_workspace_inputs(
                handle=handle,
                accepted_target_commit_inputs=accepted_inputs,
            )

        if handoff is None:
            try:
                try:
                    pinned_workspace = self._resolve_workspace(handle)
                except OwnerConflict as workspace_error:
                    if workspace_error.code == "target_run_workspace_unavailable":
                        history_query = getattr(
                            self._lifecycle, "query_handle_history", None
                        )
                        history = (
                            history_query(handle.target_ref)
                            if callable(history_query)
                            else None
                        )
                        if (
                            history is not None
                            and getattr(history, "handle_history", None)
                            and handle in history.handle_history[:-1]
                        ):
                            raise DomainRejected(
                                "fence.stale",
                                message="Target work handle superseded by newer generation.",
                            ) from workspace_error
                    raise
                if evidence.workspace_ref != pinned_workspace.workspace_ref:
                    raise OwnerConflict(
                        "target_root_completion_evidence_invalid"
                    )
                candidate = _declared_target_completion_candidate(
                    handle=handle, evidence=evidence, root_descriptor=pinned_workspace.descriptor)
                handoff = candidate.handoff
                if isinstance(candidate, InvalidDeclaredCandidate):
                    completion = self._lifecycle.accept_completion(
                        handle=handle, handoff=handoff, harness_operation_ref=evidence.operation_ref,
                        evidence_ref=evidence.evidence_ref, evidence_content_hash=evidence_content_hash,
                        workspace_ref=pinned_workspace.workspace_ref,
                        implementation_revision_ref=None, implementation_tree_hash=None,
                        result_document_hash=None, artifact_snapshot_hash=None,
                        candidate_rejection_code=candidate.issue.code,
                        candidate_rejection_feedback=candidate.issue.feedback,
                        idempotency_key='target-root-completion:' + canonical_hash({
                            'target_ref': handle.target_ref, 'target_run_ref': handle.target_run_ref,
                            'evidence_content_hash': evidence_content_hash}))
                    rejection = self._record_rejection(completion=completion, manifest_ref=None,
                        rejection=self._memory.issue_candidate_rejection(completion))
                    os.close(pinned_workspace.descriptor)
                    pinned_workspace = None
                    return self._revision_result(rejection)
                capture_plan = candidate.capture_plan
                if (
                    (capture_plan.result.is_semantic_barrier or capture_plan.result.is_technical_blocker)
                    and capture_plan.result.barrier_kind
                    and self._graph_authority is not None
                ):
                    barrier_obj = capture_plan.result.domain_fields.get(capture_plan.result.barrier_kind)
                    ev_refs = barrier_obj.get("evidence_refs") if isinstance(barrier_obj, dict) else None
                    if isinstance(ev_refs, list) and ev_refs:
                        from meta_research.errors import ContractViolation, ValidationIssueCollector
                        from meta_research.evidence_resolution import resolve_quest_evidence_ref
                        q_ref = self._workspace_resolver.query_target_workspace_quest_ref(handle)
                        ev_collector = ValidationIssueCollector()
                        for ev_idx, ev_ref in enumerate(ev_refs):
                            try:
                                resolve_quest_evidence_ref(
                                    q_ref,
                                    ev_ref,
                                    research_graph=self._graph_authority,
                                    path=f"{capture_plan.result.barrier_kind}.evidence_refs[{ev_idx}]",
                                )
                            except ContractViolation:
                                ev_collector.add(
                                    "reference.invalid",
                                    path=f"{capture_plan.result.barrier_kind}.evidence_refs[{ev_idx}]",
                                    expected="existing evidence ref visible to this Quest",
                                    message="Referenced evidence does not exist or is not visible in this Quest.",
                                )
                        if ev_collector.issues:
                            ev_rej = ev_collector.as_stage_rejection(max_items=8)
                            primary_ev_issue = ev_collector.issues[0]
                            completion = self._lifecycle.accept_completion(
                                handle=handle, handoff=handoff, harness_operation_ref=evidence.operation_ref,
                                evidence_ref=evidence.evidence_ref, evidence_content_hash=evidence_content_hash,
                                workspace_ref=pinned_workspace.workspace_ref,
                                implementation_revision_ref=None, implementation_tree_hash=None,
                                result_document_hash=None, artifact_snapshot_hash=None,
                                candidate_rejection_code=primary_ev_issue.code,
                                candidate_rejection_feedback=canonical_json(ev_rej)[:4096],
                                is_semantic_barrier=True,
                                idempotency_key='target-root-completion:' + canonical_hash({
                                    'target_ref': handle.target_ref, 'target_run_ref': handle.target_run_ref,
                                    'evidence_content_hash': evidence_content_hash}))
                            rejection = self._record_rejection(completion=completion, manifest_ref=None,
                                rejection=self._memory.issue_candidate_rejection(completion))
                            os.close(pinned_workspace.descriptor)
                            pinned_workspace = None
                            return self._revision_result(rejection)
                validate_target_completion_handoff(
                    handoff,
                    expected_target_ref=handle.target_ref,
                    expected_target_run_ref=handle.target_run_ref,
                    require_implementation=False,
                )
                canonical_json(projection_plain_value(handoff))
            except (OwnerConflict, DomainRejected):
                if pinned_workspace is not None:
                    os.close(pinned_workspace.descriptor)
                raise
            except Exception as error:
                if pinned_workspace is not None:
                    os.close(pinned_workspace.descriptor)
                raise OwnerConflict(
                    "target_root_completion_evidence_invalid"
                ) from error

        if manifest is None:
            if pinned_workspace is None:
                pinned_workspace = self._resolve_workspace(handle)
                if (
                    evidence.workspace_ref != pinned_workspace.workspace_ref
                ):
                    os.close(pinned_workspace.descriptor)
                    raise OwnerConflict(
                        "target_root_completion_evidence_invalid"
                    )
            workspace_ref = pinned_workspace.workspace_ref
            is_semantic_barrier = (
                capture_plan.result.is_semantic_barrier or capture_plan.result.is_technical_blocker
                if capture_plan is not None
                else False
            )
            with _completion_staging_directory(pinned_workspace) as staging_directory:
                try:
                    frozen = self._freeze(
                        handle=handle,
                        handoff=handoff,
                        resolved_workspace=pinned_workspace,
                        final_text=evidence.final_text,
                        staging_directory=Path(staging_directory),
                        retained_completion=completion,
                        capture_plan=capture_plan,
                    )
                    if capture_plan is not None:
                        expected_gen = getattr(capture_plan, "result_file_generation", None)
                        if expected_gen is not None:
                            try:
                                res_desc, res_info = _open_workspace_artifact(
                                    pinned_workspace.descriptor, "outputs/result.json"
                                )
                            except OwnerConflict as error:
                                raise DomainRejected(
                                    "fence.stale",
                                    message="Workspace outputs/result.json missing or replaced mid-finalization.",
                                ) from error
                            try:
                                current_gen = _file_generation_tuple(res_info)
                            finally:
                                os.close(res_desc)
                            if current_gen != expected_gen:
                                raise DomainRejected(
                                    "fence.stale",
                                    message="Workspace outputs/result.json generation changed mid-finalization.",
                                )
                except DeclaredCandidateIssue as error:
                    if completion is not None:
                        raise OwnerConflict("target_root_artifact_integrity_invalid") from error
                    feedback = error.feedback
                    completion = self._lifecycle.accept_completion(
                        handle=handle,
                        handoff=handoff,
                        harness_operation_ref=evidence.operation_ref,
                        evidence_ref=evidence.evidence_ref,
                        evidence_content_hash=evidence_content_hash,
                        workspace_ref=workspace_ref,
                        implementation_revision_ref=None,
                        implementation_tree_hash=None,
                        result_document_hash=None,
                        artifact_snapshot_hash=None,
                        candidate_rejection_code=error.code,
                        candidate_rejection_feedback=feedback,
                        is_semantic_barrier=is_semantic_barrier,
                        idempotency_key="target-root-completion:"
                        + canonical_hash(
                            {
                                "target_ref": handle.target_ref,
                                "target_run_ref": handle.target_run_ref,
                                "evidence_content_hash": evidence_content_hash,
                            }
                        ),
                    )
                    owner_rejection = self._memory.issue_candidate_rejection(
                        completion
                    )
                    rejection = self._record_rejection(
                        completion=completion,
                        manifest_ref=None,
                        rejection=owner_rejection,
                    )
                    return self._revision_result(rejection)
                finally:
                    os.close(pinned_workspace.descriptor)
                # Publish every captured byte before the AR receipt. A process exit
                # after that receipt can replay the identical inline and streamed snapshot.
                frozen = _persist_frozen_sources(frozen,
                    completion or _CompletionCustody(handle, evidence_content_hash), pinned_workspace.path.parent)
                try:
                    completion = self._lifecycle.accept_completion(
                        handle=handle,
                        handoff=handoff,
                        harness_operation_ref=evidence.operation_ref,
                        evidence_ref=evidence.evidence_ref,
                        evidence_content_hash=evidence_content_hash,
                        workspace_ref=frozen.workspace_ref,
                        implementation_revision_ref=frozen.implementation_revision_ref,
                        implementation_tree_hash=frozen.implementation_tree_hash,
                        result_document_hash=frozen.result_document_hash,
                        artifact_snapshot_hash=frozen.artifact_snapshot_hash,
                        is_semantic_barrier=is_semantic_barrier,
                        idempotency_key="target-root-completion:"
                        + canonical_hash(
                            {
                                "target_ref": handle.target_ref,
                                "target_run_ref": handle.target_run_ref,
                                "evidence_content_hash": evidence_content_hash,
                            }
                        ),
                    )
                except OwnerConflict as error:
                    details = error.details if isinstance(error.details, dict) else {}
                    if (
                        completion is not None
                        or error.code != "target_root_completion_successor_unchanged"
                        or details.get("reason") != "artifact_snapshot_unchanged"
                    ):
                        raise
                    _remove_frozen_source_root(
                        _frozen_sources_root(
                            pinned_workspace.path.parent,
                            _CompletionCustody(handle, evidence_content_hash),
                        )
                    )
                    unchanged_feedback = (
                        "Successor turn submitted the exact same workspace files and outputs/result.json "
                        "as an already-rejected completion snapshot without fixing the prior rejection. "
                        "Apply the requested correction (to outputs/result.json, research notes, or retained artifacts) "
                        "before finishing another normal turn in this Root."
                    )
                    completion = self._lifecycle.accept_completion(
                        handle=handle,
                        handoff=handoff,
                        harness_operation_ref=evidence.operation_ref,
                        evidence_ref=evidence.evidence_ref,
                        evidence_content_hash=evidence_content_hash,
                        workspace_ref=workspace_ref,
                        implementation_revision_ref=None,
                        implementation_tree_hash=None,
                        result_document_hash=None,
                        artifact_snapshot_hash=None,
                        candidate_rejection_code="target_root_completion_successor_unchanged",
                        candidate_rejection_feedback=unchanged_feedback,
                        is_semantic_barrier=is_semantic_barrier,
                        idempotency_key="target-root-completion:"
                        + canonical_hash(
                            {
                                "target_ref": handle.target_ref,
                                "target_run_ref": handle.target_run_ref,
                                "evidence_content_hash": evidence_content_hash,
                            }
                        ),
                    )
                    owner_rejection = self._memory.issue_candidate_rejection(completion)
                    rejection = self._record_rejection(
                        completion=completion,
                        manifest_ref=None,
                        rejection=owner_rejection,
                    )
                    return self._revision_result(rejection)
                memory_result = None
                try:
                    memory_result = self._memory.accept(
                        completion=completion, frozen=frozen
                    )
                finally:
                    if memory_result is not None:
                        _remove_frozen_source_root(_frozen_sources_root(pinned_workspace.path.parent, completion))
                if type(memory_result) is TargetRootOwnerRejection:
                    rejection = self._record_rejection(
                        completion=completion,
                        manifest_ref=None,
                        rejection=memory_result,
                    )
                    return self._revision_result(rejection)
                manifest = memory_result

        if completion is None:
            raise OwnerConflict("target_root_completion_integrity_invalid")
        if manifest.result_document.is_semantic_barrier:
            return TargetRootFinalizationResult(
                status="semantic_barrier",
                target_ref=handle.target_ref,
                target_run_ref=handle.target_run_ref,
                completion_ref=completion.completion_ref,
                manifest_ref=manifest.manifest_ref,
                target_commit_ref=None,
                pending_code=None,
                completion_generation=completion.generation,
            )
        if manifest.result_document.is_technical_blocker:
            return TargetRootFinalizationResult(
                status="technical_blocker",
                target_ref=handle.target_ref,
                target_run_ref=handle.target_run_ref,
                completion_ref=completion.completion_ref,
                manifest_ref=manifest.manifest_ref,
                target_commit_ref=None,
                pending_code=None,
                completion_generation=completion.generation,
            )
        graph = self._graph_authority
        if graph is None:
            return TargetRootFinalizationResult(
                status="rm_accepted",
                target_ref=handle.target_ref,
                target_run_ref=handle.target_run_ref,
                completion_ref=completion.completion_ref,
                manifest_ref=manifest.manifest_ref,
                target_commit_ref=None,
                pending_code=TARGET_ROOT_RG_PENDING_CODE,
                completion_generation=completion.generation,
            )
        try:
            accepted = graph.accept_target_commit_from_root_completion(
                completion=completion,
                manifest=manifest,
                result_document=manifest.result_document,
                idempotency_key="target-root-commit:"
                + canonical_hash(
                    {
                        "completion_ref": completion.completion_ref,
                        "manifest_ref": manifest.manifest_ref,
                        "artifact_snapshot_hash": manifest.artifact_snapshot_hash,
                    }
                ),
            )
        except OwnerConflict as error:
            if not error.code.endswith("_unavailable"):
                raise
            return TargetRootFinalizationResult(
                status="rm_accepted",
                target_ref=handle.target_ref,
                target_run_ref=handle.target_run_ref,
                completion_ref=completion.completion_ref,
                manifest_ref=manifest.manifest_ref,
                target_commit_ref=None,
                pending_code=error.code,
                completion_generation=completion.generation,
            )
        if type(accepted) is TargetRootOwnerRejection:
            rejection = self._record_rejection(
                completion=completion,
                manifest_ref=manifest.manifest_ref,
                rejection=accepted,
            )
            return self._revision_result(rejection)
        if (
            type(accepted) is not TargetRootGraphAcceptance
            or accepted.target_ref != handle.target_ref
            or accepted.target_run_ref != handle.target_run_ref
            or not accepted.target_commit_ref
            or accepted.receipt.issuer != "research_graph"
            or accepted.receipt.subject_ref != accepted.target_commit_ref
        ):
            raise OwnerConflict("target_root_graph_acceptance_invalid")
        return TargetRootFinalizationResult(
            status="completed",
            target_ref=handle.target_ref,
            target_run_ref=handle.target_run_ref,
            completion_ref=completion.completion_ref,
            manifest_ref=manifest.manifest_ref,
            target_commit_ref=accepted.target_commit_ref,
            pending_code=None,
            completion_generation=completion.generation,
        )

    def _record_rejection(
        self,
        *,
        completion: AcceptedTargetRootCompletion,
        manifest_ref: str | None,
        rejection: TargetRootOwnerRejection,
    ) -> AcceptedTargetRootCompletionRejection:
        if (
            rejection.issuer not in {"research_memory", "research_graph"}
            or not rejection.rejection_ref
            or not rejection.code
            or not rejection.feedback
            or rejection.receipt.issuer != rejection.issuer
            or rejection.receipt.kind != "target_root_completion_rejected"
            or rejection.receipt.subject_ref != completion.completion_ref
        ):
            raise OwnerConflict("target_root_completion_rejection_invalid")
        return self._lifecycle.reject_completion(
            completion=completion,
            manifest_ref=manifest_ref,
            issuer=rejection.issuer,
            rejection_ref=rejection.rejection_ref,
            code=rejection.code,
            feedback=rejection.feedback,
            receipt=rejection.receipt,
            idempotency_key="target-root-rejection:"
            + canonical_hash(
                {
                    "completion_ref": completion.completion_ref,
                    "rejection_ref": rejection.rejection_ref,
                    "issuer_receipt_ref": rejection.receipt.receipt_ref,
                }
            ),
        )

    @staticmethod
    def _revision_result(
        rejection: AcceptedTargetRootCompletionRejection,
    ) -> TargetRootFinalizationResult:
        return TargetRootFinalizationResult(
            status="revision_required",
            target_ref=rejection.target_ref,
            target_run_ref=rejection.target_run_ref,
            completion_ref=rejection.completion_ref,
            manifest_ref=rejection.manifest_ref,
            target_commit_ref=None,
            pending_code=rejection.code,
            completion_generation=rejection.generation,
            rejection_ref=rejection.rejection_ref,
            rejection_issuer=rejection.issuer,
            rejection_feedback=rejection.feedback,
        )

    def _resolve_target_commit_inputs(
        self, handle: TargetWorkHandle
    ) -> tuple[FrozenTargetCommitInput, ...]:
        source_reader = getattr(self._workspace_resolver, "target_input_commit_sources", None)
        required = (tuple(source_reader(handle)) if callable(source_reader)
                    else handle.accepted_input_target_commit_refs)
        if not required:
            return ()
        graph = self._graph_authority
        if graph is None:
            raise OwnerConflict("target_root_upstream_input_authority_unavailable")
        quest_ref = self._workspace_resolver.query_target_workspace_quest_ref(handle)
        try:
            lookup_refs = tuple(dict.fromkeys(required))
            commits = tuple(
                commit
                for offset in range(0, len(lookup_refs), 256)
                for commit in graph.query_target_commits_for_quest(
                    quest_ref, target_commit_refs=lookup_refs[offset:offset + 256]
                )
            )
        except Exception as error:
            raise OwnerConflict(
                "target_root_upstream_input_authority_invalid"
            ) from error
        by_ref: dict[str, object] = {}
        for commit in commits:
            commit_ref = getattr(commit, "commit_ref", None)
            if type(commit_ref) is not str or not commit_ref or commit_ref in by_ref:
                raise OwnerConflict("target_root_upstream_input_authority_invalid")
            by_ref[commit_ref] = commit
        accepted: list[FrozenTargetCommitInput] = []
        for commit_ref in required:
            commit = by_ref.get(commit_ref)
            target_ref = getattr(commit, "target_ref", None)
            receipt = getattr(commit, "receipt", None)
            if (
                commit is None
                or type(target_ref) is not str
                or not target_ref
                or type(receipt) is not AcceptanceReceipt
                or receipt.issuer != "research_graph"
                or receipt.kind != "target_commit_accepted"
                or receipt.subject_ref != commit_ref
            ):
                raise OwnerConflict("target_root_upstream_input_invalid")
            transition = graph.query_target_frontier_commit_transition(target_ref)
            terminal = getattr(transition, "canonical_terminal", None)
            manifest_ref = getattr(terminal, "asset_manifest_ref", None)
            if (
                transition is None
                or getattr(transition, "target_commit_ref", None) != commit_ref
                or getattr(transition, "target_ref", None) != target_ref
                or getattr(transition, "target_run_ref", None)
                != getattr(commit, "target_run_ref", None)
                or getattr(transition, "issuer_receipt", None) != receipt
                or type(manifest_ref) is not str
                or not manifest_ref
            ):
                raise OwnerConflict("target_root_upstream_input_invalid")
            root_manifest = self._memory.query(manifest_ref)
            if root_manifest is not None:
                frozen = self._memory.materialize_target_commit_input(
                    target_commit_ref=commit_ref,
                    manifest=root_manifest,
                )
            else:
                frozen = (
                    self._workspace_resolver.resolve_generic_target_commit_input(
                        transition
                    )
                )
            if (
                frozen is None
                or frozen.target_commit_ref != commit_ref
                or frozen.target_ref != target_ref
                or frozen.target_run_ref != getattr(commit, "target_run_ref", None)
                or frozen.manifest_ref != manifest_ref
            ):
                raise OwnerConflict("target_root_upstream_input_invalid")
            accepted.append(frozen)
        return tuple(accepted)

    def _resolve_workspace(
        self, handle: TargetWorkHandle
    ) -> _PinnedWorkspaceRoot:
        """Resolve the stable workspace identity before candidate validation."""

        try:
            workspace_ref, workspace_root = (
                self._workspace_resolver.resolve_target_workspace(
                    target_ref=handle.target_ref,
                    target_run_ref=handle.target_run_ref,
                    root_session_ref=handle.root_session_ref,
                    attempt_ref=handle.execution_attempt_ref,
                    fence_ref=handle.execution_fence_ref,
                )
            )
        except OwnerConflict:
            raise
        except Exception as error:
            raise OwnerConflict("target_root_workspace_unavailable") from error
        if (
            type(workspace_ref) is not str
            or not workspace_ref
            or not isinstance(workspace_root, Path)
            or not workspace_root.is_absolute()
        ):
            raise OwnerConflict("target_root_workspace_unavailable")
        return _pin_workspace_root(workspace_ref, workspace_root)

    def _freeze(
        self,
        *,
        handle: TargetWorkHandle,
        handoff: TargetCompletionHandoff,
        resolved_workspace: _PinnedWorkspaceRoot,
        final_text: str,
        staging_directory: Path | None = None,
        retained_completion: AcceptedTargetRootCompletion | None = None,
        capture_plan: _ResultCapturePlan | None = None,
    ) -> _FrozenWorkspace:
        workspace_ref = resolved_workspace.workspace_ref
        root_descriptor = resolved_workspace.descriptor
        declared_implementation = tuple(
            artifact
            for artifact in handoff.artifacts
            if artifact.role == "implementation"
        )
        if any(
            artifact.relative_path != "implementation"
            and not artifact.relative_path.startswith("implementation/")
            for artifact in declared_implementation
        ):
            raise OwnerConflict("target_implementation_workspace_invalid")
        frozen_artifacts: list[_FrozenArtifact] = []
        declarations = handoff.artifacts
        if retained_completion is not None:
            protocol = _frozen_sources_root(resolved_workspace.path.parent, retained_completion) / "protocol.json"
            if not protocol.is_file() or protocol.is_symlink():
                raise OwnerConflict("target_root_artifact_integrity_invalid")
            try:
                version = json.loads(protocol.read_text(encoding="utf-8")).get("schema_ref")
            except (OSError, ValueError) as error:
                raise OwnerConflict("target_root_artifact_integrity_invalid") from error
            if version != SELECTION_MANIFEST_SCHEMA:
                raise OwnerConflict("target_root_manifest_protocol_unsupported")
        if capture_plan is not None and (capture_plan.handoff != handoff or retained_completion is not None):
            raise OwnerConflict("target_root_artifact_integrity_invalid")
        physical = capture_plan.physical if capture_plan is not None else _physical_capture_declarations(declarations)
        for ordinal, artifact in enumerate(physical):
            frozen_artifact = None
            if capture_plan is not None and artifact.role == "result" and artifact.relative_path == handoff.result_document_path:
                frozen_artifact = _FrozenArtifact(
                    ordinal=ordinal, role=artifact.role, declared_relative_path=artifact.relative_path,
                    artifact_kind="file", media_type="application/json", content=capture_plan.raw,
                    content_hash=capture_plan.raw_hash, tree_hash=capture_plan.raw_hash)
            if retained_completion is not None:
                frozen_artifact = _reuse_frozen_artifact(
                    _frozen_sources_root(resolved_workspace.path.parent, retained_completion),
                    ordinal, artifact.role, artifact.relative_path,
                )
            if frozen_artifact is None:
                if retained_completion is not None:
                    raise OwnerConflict("target_root_artifact_integrity_invalid")
                frozen_artifact = _freeze_artifact(
                    root_descriptor,
                    ordinal,
                    artifact.role,
                    artifact.relative_path,
                    staging_directory=staging_directory,
                )
            frozen_artifacts.append(frozen_artifact)
        # These are verified Harness bytes, not a filesystem claim. Keep
        # the original final statement as an RM asset even when the root
        # left no research-note.md or the native session later compacts.
        content = final_text.encode("utf-8")
        digest = hashlib.sha256(content).hexdigest()
        frozen_artifacts.append(_FrozenArtifact(
            ordinal=len(frozen_artifacts), role="analysis",
            declared_relative_path=FINAL_STATEMENT_PATH, artifact_kind="file",
            media_type="text/markdown; charset=utf-8", content=content,
            content_hash=digest, tree_hash=digest))
        artifacts = tuple(frozen_artifacts)
        result_matches = tuple(
            item
            for item in artifacts
            if item.role == "result"
            and item.declared_relative_path == handoff.result_document_path
        )
        if len(result_matches) != 1 or result_matches[0].artifact_kind != "file":
            raise OwnerConflict("target_root_result_document_invalid")
        result = capture_plan.result if capture_plan is not None else _decode_result_document_bytes(result_matches[0].content)
        implementation = tuple(
            item for item in artifacts if item.role == "implementation"
        )
        from meta_research.formal_run_bindings import implementation_set_hash
        selections = tuple(_frozen_logical_selection(artifact, artifacts) for artifact in declarations)
        # Harness text is a separate physical/logical artifact, outside workspace declarations.
        selections += (_frozen_logical_selection(TargetCompletionArtifact(
            role="analysis", relative_path=FINAL_STATEMENT_PATH), artifacts),)
        impl_selections = [
            {**item, 'selection_protocol': SELECTION_MANIFEST_SCHEMA}
            for item in selections if item['role'] == 'implementation'
        ]
        if impl_selections:
            implementation_tree_hash = implementation_set_hash(impl_selections)
        elif result.is_semantic_barrier or result.is_technical_blocker:
            implementation_tree_hash = canonical_hash({
                "schema_ref": "meta-research/target-root-barrier-no-implementation/v1",
                "result_document_hash": result.content_hash,
            })
        else:
            implementation_tree_hash = canonical_hash({
                "schema_ref": "meta-research/target-root-no-implementation/v1",
                "result_document_hash": result.content_hash,
            })
        snapshot_hash = canonical_hash({
            'schema_ref': 'meta-research/target-root-artifact-snapshot/v2',
            'target_ref': handle.target_ref, 'target_run_ref': handle.target_run_ref,
            'workspace_ref': workspace_ref,
            'artifacts': [item.snapshot_value() for item in artifacts],
            'selections': selections,
        })
        from meta_research.owners.common import short_ref_from_hash
        implementation_revision_ref = short_ref_from_hash(
            "target_impl", implementation_tree_hash
        )
        retained = result.domain_fields.get("retained_artifacts", ())
        frozen_roles = {item['declared_relative_path']: item['role'] for item in selections}
        if any(frozen_roles.get(item["path"]) != item["role"] for item in retained):
            raise OwnerConflict("target_root_retained_artifact_unbound")
        return _FrozenWorkspace(
            workspace_ref=workspace_ref,
            artifacts=artifacts,
            implementation_revision_ref=implementation_revision_ref,
            implementation_tree_hash=implementation_tree_hash,
            result_document=result,
            result_document_hash=result.content_hash,
            artifact_snapshot_hash=snapshot_hash,
            selections=selections, schema_ref=SELECTION_MANIFEST_SCHEMA,
        )


def target_root_manifest_projection(manifest):
    if manifest.schema_ref != SELECTION_MANIFEST_SCHEMA:
        raise OwnerConflict('target_root_manifest_protocol_unsupported')
    return projection_plain_value(manifest)


def _physical_capture_declarations(declarations):
    return tuple(item for item in declarations if not any(
        item.relative_path.startswith(parent.relative_path + '/')
        for parent in declarations if parent != item))


def _frozen_logical_selection(declaration, artifacts):
    """Resolve from captured bytes only, never reopen an overlapping live child."""
    from meta_research.content_selection import selection_tree

    parents = [item for item in artifacts if declaration.relative_path == item.declared_relative_path
               or declaration.relative_path.startswith(item.declared_relative_path + '/')]
    if len(parents) != 1:
        raise OwnerConflict('target_formal_artifact_selection_ambiguous')
    parent = parents[0]
    path = declaration.relative_path[len(parent.declared_relative_path):].lstrip('/') or None
    if parent.artifact_kind == 'file':
        entries = [{'path': Path(parent.declared_relative_path).name,
                    'sha256': parent.content_hash, 'size': parent.byte_count}]
        tree = selection_tree('file', entries, (), path)
    else:
        # Capture/retained-custody verification hashes this parent once. Every
        # overlapping scope filters the same immutable metadata, without I/O.
        try:
            tree = selection_tree('directory', parent.tree_entries, parent.tree_directories, path)
        except OwnerConflict as error:
            if error.code == 'content_selection_not_found':
                raise DeclaredCandidateIssue('target_root_artifact_missing', '$artifact', declaration.relative_path,
                    'declared source path is absent from the safely captured directory; restore the exact source '
                    'or correct its declaration while preserving original evidence') from error
            raise
    return {'declared_relative_path': declaration.relative_path, 'role': declaration.role,
            'artifact_kind': tree.kind, 'tree_hash': tree.selected_hash,
            'byte_count': tree.byte_count,
            'media_type': parent.media_type if path is None else 'application/octet-stream',
            'capture_path': parent.declared_relative_path, 'path': path}


def _verify_manifest_selections(entries, selections):
    from meta_research.content_selection import selection_path
    required = {'declared_relative_path', 'role', 'artifact_kind', 'tree_hash',
                'byte_count', 'media_type', 'path', 'asset_binding'}
    seen = set()
    for selected in selections:
        if not isinstance(selected, dict) or set(selected) != required:
            raise OwnerConflict('target_root_manifest_integrity_invalid')
        path = selected['declared_relative_path']
        try:
            validate_bundle_relative_path(path)
            selection_path(selected['path'])
        except (ValueError, OwnerConflict) as error:
            raise OwnerConflict('target_root_manifest_integrity_invalid') from error
        if path in seen or selected['artifact_kind'] not in {'file', 'directory'}:
            raise OwnerConflict('target_root_manifest_integrity_invalid')
        seen.add(path)
        parents = [entry for entry in entries if entry['binding'] == selected['asset_binding']
                   and path == entry['declared_relative_path'] + (
                       '/' + selected['path'] if selected['path'] is not None else '')]
        if len(parents) != 1 or (selected['path'] is not None and parents[0]['artifact_kind'] != 'directory'):
            raise OwnerConflict('target_root_manifest_integrity_invalid')
        if (selected['role'] not in TARGET_COMPLETION_ARTIFACT_ROLES
                or not isinstance(selected['tree_hash'], str) or len(selected['tree_hash']) != 64
                or type(selected['byte_count']) is not int or selected['byte_count'] < 0):
            raise OwnerConflict('target_root_manifest_integrity_invalid')

def _declared_target_completion_candidate(*, handle, evidence, root_descriptor):
    # The caller has already validated the real handle, evidence, fence and workspace.
    fallback = TargetCompletionHandoff(
        schema_ref='meta-research/target-completion-handoff/v1', target_ref=handle.target_ref,
        target_run_ref=handle.target_run_ref, status='completed',
        artifacts=tuple(TargetCompletionArtifact(role=role, relative_path=path)
                        for role, path in _SYSTEM_TARGET_COMPLETION_REQUIRED_ARTIFACTS),
        result_document_path='outputs/result.json',
        summary='System-bound invalid Target declaration; final_text_sha256=' + evidence.final_text_sha256 + '.')
    try:
        gen_desc, gen_info = _open_workspace_artifact(root_descriptor, 'outputs/result.json')
    except OwnerConflict:
        result_file_generation = None
    else:
        os.close(gen_desc)
        result_file_generation = _file_generation_tuple(gen_info)
    try:
        raw = _read_result_draft_bytes(root_descriptor)
        try:
            result = _decode_result_document_bytes(raw)
        except DeclaredCandidateIssue:
            raise
        except OwnerConflict as error:
            raise DeclaredCandidateIssue(error.code, '$', 'outputs/result.json',
                getattr(error, 'feedback', 'invalid result declaration (' + error.code + ')')) from error
        handoff = _system_target_completion_handoff(handle=handle, evidence=evidence,
                                                    root_descriptor=root_descriptor, document=result)
        for index, declaration in enumerate(handoff.artifacts):
            try:
                validate_bundle_relative_path(declaration.relative_path)
            except TargetImplementationBundleError as error:
                raise DeclaredCandidateIssue('target_root_declaration_invalid',
                    f'$.artifacts[{index}].relative_path', declaration.relative_path,
                    'expected a canonical relative path') from error
        return DeclaredCandidate(handoff, _ResultCapturePlan(
            handoff=handoff, result=result, raw=raw,
            raw_hash=hashlib.sha256(raw).hexdigest(),
            physical=_physical_capture_declarations(handoff.artifacts),
            result_file_generation=result_file_generation))
    except DeclaredCandidateIssue as issue:
        return InvalidDeclaredCandidate(fallback, issue)

def _system_target_completion_handoff(
    *,
    handle: TargetWorkHandle,
    evidence: TargetRootCompletionEvidence,
    root_descriptor: int,
    document: TargetRootResultDocument | None = None,
) -> TargetCompletionHandoff:
    """Derive the handoff from declared and conventional descriptor-safe paths."""

    if evidence.final_text is None or evidence.final_text_sha256 is None:
        raise OwnerConflict("target_root_completion_evidence_invalid")
    if document is None:
        descriptor, info = _open_workspace_artifact(root_descriptor, "outputs/result.json")
        try:
            document = _decode_result_document_bytes(_read_stable_regular_file(descriptor, info,
                result_document=True, relative_path='outputs/result.json'))
        finally:
            os.close(descriptor)
    is_barrier = document.is_semantic_barrier or document.is_technical_blocker
    barrier_kind = document.barrier_kind
    retained = document.domain_fields.get("retained_artifacts", ())
    document = document.as_dict()
    artifacts = [
        TargetCompletionArtifact(role=role, relative_path=relative_path)
        for role, relative_path in _SYSTEM_TARGET_COMPLETION_REQUIRED_ARTIFACTS
        if not (role == "implementation" and not _workspace_artifact_has_non_ignored_impl(root_descriptor, relative_path))
    ]
    if is_barrier and barrier_kind and isinstance(document.get(barrier_kind), dict):
        raw_barrier_ap = document[barrier_kind].get("artifact_paths") or ()
        existing_paths = {item.relative_path for item in artifacts}
        for rel in raw_barrier_ap:
            if isinstance(rel, str) and rel not in existing_paths and _workspace_artifact_exists(root_descriptor, rel):
                role = _default_role_for_path(rel)
                artifacts.append(TargetCompletionArtifact(role=role, relative_path=rel))
                existing_paths.add(rel)
    if not is_barrier:
        selected_paths = []
        has_omitted_impl = False
        has_explicit_empty_impl = False
        runs = document.get('runs', [])
        for run in runs if isinstance(runs, list) else ():
            if not isinstance(run, dict) or run.get('variant_run_ref') or run.get('status', 'executed') not in ('executed', 'failed'):
                continue
            paths = run.get('implementation_paths')
            if paths is None:
                has_omitted_impl = True
                continue
            if not isinstance(paths, list) or any(
                not isinstance(path, str)
                or (path != 'implementation' and not path.startswith('implementation/'))
                or any(part in {'', '.', '..'} for part in path.split('/'))
                for path in paths
            ) or len(set(paths)) != len(paths):
                raise DeclaredCandidateIssue('input.invalid',
                    'runs[].implementation_paths', 'list', 'expected canonical implementation file or directory paths')
            if not paths:
                has_explicit_empty_impl = True
                continue
            selected_paths.extend(paths)
        if selected_paths:
            selected_paths = sorted(set(selected_paths))
            if not has_omitted_impl:
                artifacts = [artifact for artifact in artifacts if artifact.role != 'implementation']
            existing_impl = {artifact.relative_path for artifact in artifacts if artifact.role == 'implementation'}
            extra_impl = [
                TargetCompletionArtifact(role='implementation', relative_path=path)
                for path in selected_paths
                if path not in existing_impl
            ]
            artifacts[0:0] = extra_impl
        elif has_explicit_empty_impl and not has_omitted_impl:
            artifacts = [artifact for artifact in artifacts if artifact.role != 'implementation']
        for role, relative_path in _SYSTEM_TARGET_COMPLETION_OPTIONAL_ARTIFACTS:
            if _workspace_artifact_exists(root_descriptor, relative_path):
                boundaries = _declared_artifact_boundaries(document, retained, relative_path, role)
                paths = (
                    _declared_boundary_artifact_paths(root_descriptor, relative_path, boundaries)
                    if boundaries else _subject_artifact_paths(root_descriptor, relative_path, role)
                )
                artifacts.extend(
                    TargetCompletionArtifact(
                        role=role,
                        relative_path=path,
                    )
                    for path in paths
                )
    retained_by_path = {
        item["path"]: TargetCompletionArtifact(
            role=item["role"], relative_path=item["path"])
        for item in retained
    }
    artifacts = [retained_by_path.pop(item.relative_path, item) for item in artifacts]
    artifacts.extend(retained_by_path.values())
    by_path = {item.relative_path: item for item in artifacts}
    raw_cands = document.get('candidates') if isinstance(document.get('candidates'), dict) else {}
    for field in ('datasets', 'environments', 'literature'):
        for candidate in raw_cands.get(field, []) if isinstance(raw_cands.get(field, []), list) else ():
            path = candidate.get('path') if isinstance(candidate, dict) else None
            if not isinstance(path, str) or path in by_path:
                continue
            parents = [item for item in artifacts if path.startswith(item.relative_path + '/')]
            if parents:
                role = min(parents, key=lambda item: len(item.relative_path)).role
                by_path[path] = TargetCompletionArtifact(role=role, relative_path=path)
    artifacts = list(by_path.values())
    final_text_bytes = evidence.final_text.encode("utf-8")
    summary = (
        "System-bound Target root completion; final_text_sha256="
        f"{evidence.final_text_sha256}; "
        f"final_text_utf8_bytes={len(final_text_bytes)}."
    )
    return TargetCompletionHandoff(
        schema_ref="meta-research/target-completion-handoff/v1",
        target_ref=handle.target_ref,
        target_run_ref=handle.target_run_ref,
        status="completed",
        artifacts=tuple(artifacts),
        result_document_path="outputs/result.json",
        summary=summary,
    )


def _declared_artifact_boundaries(document, retained, relative_path, role):
    """Honor exact retention and production selections; RG owns attribution."""
    if role not in {'data', 'analysis', 'environment', 'literature', 'log', 'checkpoint'}:
        return ()
    selected = []
    selected.extend(item["path"] for item in retained)
    runs = document.get('runs', [])
    for run in runs if isinstance(runs, list) else ():
        if not isinstance(run, dict) or run.get('status', 'executed') not in ('executed', 'failed'):
            continue
        producers = [] if run.get('variant_run_ref') else [run]
        evaluations = run.get('evaluations', [])
        if isinstance(evaluations, list):
            producers.extend(attempt for attempt in evaluations if isinstance(attempt, dict)
                and attempt.get('status', 'executed') in ('executed', 'failed')
                and not attempt.get('evaluation_attempt_ref'))
        for producer in producers:
            declared = producer.get('checkpoint_paths' if role == 'checkpoint' else 'artifact_paths')
            if isinstance(declared, list):
                selected.extend(declared)
    raw_cands = document.get('candidates') if isinstance(document.get('candidates'), dict) else {}
    for field, field_roles in (
        ('datasets', {'data', 'analysis'}),
        ('environments', {'environment', 'data', 'analysis'}),
        ('literature', {'literature', 'analysis'}),
    ):
        candidates = raw_cands.get(field, [])
        if role in field_roles and isinstance(candidates, list):
            selected.extend(candidate.get('path') for candidate in candidates
                            if isinstance(candidate, dict) and isinstance(candidate.get('path'), str))
    paths = set()
    for path in selected:
        try:
            path = validate_bundle_relative_path(path)
        except TargetImplementationBundleError:
            continue
        if path == relative_path or path.startswith(relative_path + '/'):
            paths.add(path)
    return tuple(sorted(paths))


def _validate_retained_artifacts(document):
    """Validate retention once when decoding this result document's bytes."""
    issues = validate_retained_artifacts_declaration(document)
    if issues:
        issue = issues[0]
        raise DeclaredCandidateIssue(issue.code, issue.path or "$", None, issue.message or issue.code)


def _declared_boundary_artifact_paths(root_descriptor, relative_path, boundaries):
    selected = set(_dataset_boundary_artifact_paths(root_descriptor, relative_path, boundaries))
    # Different producers may explicitly select a collection and an exact child.
    # Keep both exact assets; equal paths still share one manifest entry.
    for path in boundaries:
        if path in selected:
            continue
        try:
            exists = _workspace_artifact_exists(root_descriptor, path)
        except OwnerConflict as error:
            if error.code != 'target_root_artifact_type_unsupported':
                raise
            # An existing file cannot contain the declared child. Keep the
            # discovered file for freezing; RG can return selection feedback.
            continue
        if exists:
            selected.add(path)
    return tuple(sorted(selected))


def _dataset_boundary_artifact_paths(root_descriptor, relative_path, boundaries):
    """Split only selected ancestors, retaining every other branch exactly once."""
    if relative_path in boundaries:
        return (relative_path,)
    if not any(path.startswith(relative_path + '/') for path in boundaries):
        return (relative_path,)
    try:
        descriptor, info = _open_workspace_artifact(root_descriptor, relative_path)
    except OwnerConflict:
        # The ordinary freezer will reject unsafe links or missing artifacts
        # through its existing recoverable candidate boundary.
        return (relative_path,)
    try:
        if not stat.S_ISDIR(info.st_mode):
            return (relative_path,)
        names = sorted(os.listdir(descriptor))
    finally:
        os.close(descriptor)
    if not names:
        return (relative_path,)
    return tuple(
        selected
        for name in names
        for selected in _dataset_boundary_artifact_paths(
            root_descriptor, relative_path + '/' + name, boundaries,
        )
    )


def _subject_artifact_paths(root_descriptor: int, relative_path: str, role: str) -> tuple[str, ...]:
    """Keep selected states, execution logs and reports individually addressable.

    A bounded top-level split preserves all bytes, including child directories.
    Larger collections stay one exact directory asset rather than exploding
    the completion graph. Descriptor-based freezing retains path protections.
    """
    if role not in {'checkpoint', 'log', 'analysis', 'data', 'environment', 'literature'}:
        return (relative_path,)
    try:
        descriptor, info = _open_workspace_artifact(root_descriptor, relative_path)
    except OwnerConflict:
        return (relative_path,)
    try:
        if not stat.S_ISDIR(info.st_mode):
            return (relative_path,)
        names = sorted(os.listdir(descriptor))
        if role == 'checkpoint' and not names:
            return ()
        if not names or len(names) > 30:
            return (relative_path,)
        return tuple(relative_path + '/' + name for name in names)
    finally:
        os.close(descriptor)


def _workspace_artifact_exists(
    root_descriptor: int,
    relative_path: str,
) -> bool:
    """Probe one fixed path without following a workspace symlink."""

    try:
        descriptor, _info = _open_workspace_artifact(
            root_descriptor,
            relative_path,
        )
    except OwnerConflict as error:
        if error.code == "target_root_artifact_missing":
            return False
        if error.code == "target_root_artifact_symlink_forbidden":
            # Include the fixed declaration so the normal freeze path records
            # the same fail-closed error as a recoverable candidate rejection.
            return True
        raise
    os.close(descriptor)
    return True


def _default_role_for_path(relative_path: str) -> str:
    for prefix, role in (
        ("outputs/data", "data"),
        ("outputs/checkpoints", "checkpoint"),
        ("outputs/analysis", "analysis"),
        ("outputs/environments", "environment"),
        ("outputs/literature", "literature"),
        ("logs", "log"),
        ("implementation", "implementation"),
    ):
        if relative_path == prefix or relative_path.startswith(prefix + "/"):
            return role
    return "analysis"


def _workspace_artifact_has_non_ignored_impl(
    root_descriptor: int,
    relative_path: str,
) -> bool:
    """Return True iff implementation path exists and contains at least one non-ignored entry."""
    try:
        descriptor, info = _open_workspace_artifact(root_descriptor, relative_path)
    except OwnerConflict as error:
        if error.code == "target_root_artifact_missing":
            return False
        if error.code == "target_root_artifact_symlink_forbidden":
            return True
        raise
    try:
        if not stat.S_ISDIR(info.st_mode):
            return True
        # Hold only one directory FD per DFS ancestor (never accumulate sibling FDs).
        open_fds: list[int] = []
        try:
            def _has_non_ignored_in_dir(dir_fd: int) -> bool:
                try:
                    names = os.listdir(dir_fd)
                except OSError:
                    return True
                subdirs: list[str] = []
                for name in names:
                    if name in IMPLEMENTATION_IGNORE_COMPONENTS:
                        continue
                    try:
                        st = os.lstat(name, dir_fd=dir_fd)
                    except OSError:
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        subdirs.append(name)
                    else:
                        return True
                for sub in subdirs:
                    try:
                        sub_fd = os.open(
                            sub,
                            os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0),
                            dir_fd=dir_fd,
                        )
                    except OSError:
                        return True
                    open_fds.append(sub_fd)
                    try:
                        if _has_non_ignored_in_dir(sub_fd):
                            return True
                    finally:
                        open_fds.pop()
                        os.close(sub_fd)
                return False

            return _has_non_ignored_in_dir(descriptor)
        finally:
            while open_fds:
                os.close(open_fds.pop())
    finally:
        os.close(descriptor)


def _completion_text_binding_is_valid(
    evidence: TargetRootCompletionEvidence,
) -> bool:
    if (
        type(evidence.workspace_ref) is not str
        or not evidence.workspace_ref
        or type(evidence.final_text) is not str
        or not evidence.final_text
        or type(evidence.final_text_sha256) is not str
        or len(evidence.final_text_sha256) != 64
    ):
        return False
    try:
        final_text_bytes = evidence.final_text.encode("utf-8")
    except UnicodeError:
        return False
    return hashlib.sha256(final_text_bytes).hexdigest() == (
        evidence.final_text_sha256
    )


def _validate_evidence(
    evidence: TargetRootCompletionEvidence, *, handle: TargetWorkHandle
) -> None:
    if (
        type(evidence) is not TargetRootCompletionEvidence
        or evidence.target_ref != handle.target_ref
        or evidence.target_run_ref != handle.target_run_ref
        or evidence.attempt_ref != handle.execution_attempt_ref
        or evidence.root_session_ref != handle.root_session_ref
        or evidence.fence_ref != handle.execution_fence_ref
        or type(evidence.native_session_ref) is not str
        or not evidence.native_session_ref
        or type(evidence.operation_ref) is not str
        or not evidence.operation_ref
        or type(evidence.evidence_ref) is not str
        or not evidence.evidence_ref
        or type(evidence.attempt_generation) is not int
        or isinstance(evidence.attempt_generation, bool)
        or evidence.attempt_generation < 1
        or type(evidence.operation_generation) is not int
        or isinstance(evidence.operation_generation, bool)
        or evidence.operation_generation < 1
        or type(evidence.evidence_sequence) is not int
        or isinstance(evidence.evidence_sequence, bool)
        or evidence.evidence_sequence < 0
        or type(evidence.observed_at) is not float
        or not math.isfinite(evidence.observed_at)
        or not _completion_text_binding_is_valid(evidence)
    ):
        raise OwnerConflict("target_root_completion_evidence_invalid")


def _pin_workspace_root(workspace_ref: str, value: Path) -> _PinnedWorkspaceRoot:
    if any(part in {"", ".", ".."} for part in value.parts[1:]):
        raise OwnerConflict("target_root_workspace_invalid")
    try:
        descriptor = os.open("/", _directory_open_flags())
    except OSError as error:
        raise OwnerConflict("target_root_workspace_unavailable") from error
    try:
        for part in value.parts[1:]:
            next_descriptor = _open_directory_component(
                descriptor,
                part,
                missing_code="target_root_workspace_unavailable",
                symlink_code="target_root_workspace_invalid",
                invalid_code="target_root_workspace_invalid",
            )
            os.close(descriptor)
            descriptor = next_descriptor
        return _PinnedWorkspaceRoot(
            workspace_ref=workspace_ref,
            path=value,
            descriptor=descriptor,
        )
    except Exception:
        os.close(descriptor)
        raise


def _freeze_artifact(
    root_descriptor: int, ordinal: int, role: str, relative_path: str,
    *, staging_directory: Path | None = None,
) -> _FrozenArtifact:
    try:
        descriptor, info = _open_workspace_artifact(root_descriptor, relative_path)
    except OwnerConflict as error:
        if error.code == "target_root_artifact_missing":
            raise DeclaredCandidateIssue(error.code, '$artifact', relative_path,
                'declared source file is missing; restore the exact source or correct its declared path, preserving evidence') from error
        raise
    try:
        if stat.S_ISREG(info.st_mode):
            if info.st_size > TARGET_ROOT_INLINE_ARTIFACT_BYTES and role != "result":
                return _freeze_streamed_artifact(descriptor, info, ordinal, role,
                                                relative_path, staging_directory)
            content = _read_stable_regular_file(descriptor, info, result_document=role == "result",
                relative_path=relative_path, candidate_issue=True)
            content_hash = hashlib.sha256(content).hexdigest()
            return _FrozenArtifact(
                ordinal=ordinal,
                role=role,
                declared_relative_path=relative_path,
                artifact_kind="file",
                media_type=(
                    "application/json"
                    if role == "result"
                    else "application/octet-stream"
                ),
                content=content,
                content_hash=content_hash,
                tree_hash=content_hash,
            )
        if stat.S_ISDIR(info.st_mode):
            return _freeze_streamed_artifact(descriptor, info, ordinal, role,
                                            relative_path, staging_directory)
        raise DeclaredCandidateIssue("target_root_artifact_type_unsupported", "$artifact", relative_path)
    finally:
        os.close(descriptor)


def _completion_staging_directory(workspace: _PinnedWorkspaceRoot):
    try:
        return TemporaryDirectory(prefix=".target-completion-", dir=workspace.path.parent)
    except OSError as error:
        os.close(workspace.descriptor)
        raise OwnerConflict("target_root_artifact_storage_unavailable") from error


def _frozen_sources_root(workspace_parent: Path,
                         completion: AcceptedTargetRootCompletion) -> Path:
    return workspace_parent / ".target-completion-intakes" / canonical_hash({
        "target_ref": completion.handle.target_ref,
        "target_run_ref": completion.handle.target_run_ref,
        "evidence_content_hash": completion.evidence_content_hash,
    })


def _frozen_artifact_path(workspace_parent: Path,
                          completion: AcceptedTargetRootCompletion, ordinal: int) -> Path:
    return _frozen_sources_root(workspace_parent, completion) / f"artifact-{ordinal:04d}"


def _reuse_frozen_artifact(root: Path, ordinal: int, role: str,
                          relative_path: str) -> _FrozenArtifact | None:
    """Read private custody without recopying it; AR still checks the whole snapshot.

    Only an exact verified completion supplies this root. Both inline files and
    native directories come from private custody; no live workspace fallback exists.
    """
    try:
        root.lstat()
    except FileNotFoundError:
        return None
    metadata_path = root / f"artifact-{ordinal:04d}.json"
    if metadata_path.exists():
        if metadata_path.is_symlink():
            raise OwnerConflict("target_root_artifact_integrity_invalid")
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise OwnerConflict("target_root_artifact_integrity_invalid") from error
        if (metadata.get("ordinal") != ordinal or metadata.get("role") != role
                or metadata.get("declared_relative_path") != relative_path):
            raise OwnerConflict("target_root_artifact_integrity_invalid")
        if metadata.get("inline"):
            inline_path = root / f"artifact-{ordinal:04d}.inline"
            if inline_path.is_symlink():
                raise OwnerConflict("target_root_artifact_integrity_invalid")
            content = inline_path.read_bytes()
            if hashlib.sha256(content).hexdigest() != metadata.get("content_hash"):
                raise OwnerConflict("target_root_artifact_integrity_invalid")
            return _FrozenArtifact(ordinal=ordinal, role=role, declared_relative_path=relative_path,
                artifact_kind=metadata["artifact_kind"], media_type=metadata["media_type"],
                content=content, content_hash=metadata["content_hash"], tree_hash=metadata["tree_hash"])
    pinned = _pin_workspace_root("retained-target-completion", root)
    try:
        try:
            descriptor, info = _open_artifact_component(
                pinned.descriptor, f"artifact-{ordinal:04d}", relative_path=relative_path
            )
        except OwnerConflict as error:
            if error.code == "target_root_artifact_missing":
                return None
            raise
        try:
            reused = _freeze_streamed_artifact(
                descriptor, info, ordinal, role, relative_path, None,
                retained_source=root / f"artifact-{ordinal:04d}",
            )
            if metadata_path.exists() and (
                reused.content_hash != metadata.get("content_hash")
                or reused.tree_hash != metadata.get("tree_hash")
            ):
                raise OwnerConflict("target_root_artifact_integrity_invalid")
            return reused
        finally:
            os.close(descriptor)
    finally:
        os.close(pinned.descriptor)


def _persist_frozen_sources(frozen: _FrozenWorkspace, completion: AcceptedTargetRootCompletion,
                            workspace_parent: Path) -> _FrozenWorkspace:
    try:
        return _publish_frozen_sources(frozen, completion, workspace_parent)
    except OSError as error:
        raise OwnerConflict("target_root_artifact_storage_unavailable") from error


def _publish_frozen_sources(frozen: _FrozenWorkspace, completion: AcceptedTargetRootCompletion,
                            workspace_parent: Path) -> _FrozenWorkspace:
    """Publish stable intake locators that survive partial acceptance and retry.

    A queued RM job may still need its source after this call returns. Keep
    those service-owned files until RM has accepted the complete manifest or
    issued a terminal candidate rejection. Content and completion identity bind
    the path, so recreating a snapshot never changes the intake request hash.
    """
    parent = workspace_parent / ".target-completion-intakes"
    root = _frozen_sources_root(workspace_parent, completion)
    for directory in (parent, root):
        directory.mkdir(mode=0o700, exist_ok=True)
        if not stat.S_ISDIR(directory.lstat().st_mode):
            raise OwnerConflict("target_root_artifact_storage_unavailable")
    artifacts = []
    for artifact in frozen.artifacts:
        if artifact.declared_relative_path == FINAL_STATEMENT_PATH:
            artifacts.append(artifact)
            continue
        metadata = {**artifact.snapshot_value(), "inline": artifact.source_path is None}
        metadata_path = root / f"artifact-{artifact.ordinal:04d}.json"
        if artifact.source_path is None:
            destination = root / f"artifact-{artifact.ordinal:04d}.inline"
            if destination.exists():
                if destination.read_bytes() != artifact.content:
                    raise OwnerConflict("target_root_artifact_integrity_invalid")
            else:
                with destination.open("xb") as stream:
                    stream.write(artifact.content)
                    stream.flush()
                    os.fsync(stream.fileno())
            metadata_path.write_text(canonical_json(metadata), encoding="utf-8")
            artifacts.append(artifact)
            continue
        destination = _frozen_artifact_path(workspace_parent, completion, artifact.ordinal)
        try:
            existing = destination.lstat()
        except FileNotFoundError:
            try:
                if artifact.artifact_kind == "file":
                    os.link(artifact.source_path, destination, follow_symlinks=False)
                    artifact.source_path.unlink()
                else:
                    artifact.source_path.rename(destination)
            except FileExistsError:
                pass
            existing = destination.lstat()
        valid_type = stat.S_ISDIR(existing.st_mode) if artifact.artifact_kind == "directory" else stat.S_ISREG(existing.st_mode)
        if not valid_type:
            raise OwnerConflict("target_root_artifact_storage_unavailable")
        metadata_path.write_text(canonical_json(metadata), encoding="utf-8")
        artifacts.append(replace(artifact, source_path=destination))
    (root / "protocol.json").write_text(canonical_json({"schema_ref": frozen.schema_ref}), encoding="utf-8")
    return replace(frozen, artifacts=tuple(artifacts))


def _remove_frozen_source_root(root: Path) -> None:
    if root.parent.name != ".target-completion-intakes" or root.is_symlink():
        raise OwnerConflict("target_root_artifact_storage_unavailable")
    try:
        shutil.rmtree(root)
    except FileNotFoundError:
        pass
    try:
        root.parent.rmdir()
    except OSError:
        # Another completion may still own its pending intake snapshots.
        pass


def _freeze_streamed_artifact(descriptor: int, info: os.stat_result, ordinal: int,
                              role: str, relative_path: str,
                              staging_directory: Path | None, *,
                              retained_source: Path | None = None) -> _FrozenArtifact:
    """Copy from pinned descriptors to a private snapshot using bounded reads.

    RM receives this service-owned snapshot, never a reopened mutable Target
    path. Its accepted hash must match this independently frozen content. The
    caller keeps staging outside the Target workspace, on its storage volume,
    and removes it after acceptance or failure.

    A retained_source is already private custody for the exact AR completion:
    read and hash it with the same descriptor checks, without another copy.
    """
    if staging_directory is None and retained_source is None:
        raise OwnerConflict("target_root_artifact_storage_unavailable")
    destination = retained_source if retained_source is not None else staging_directory / f"artifact-{ordinal:04d}"
    states: dict[str, tuple[object, ...]] = {}
    directories: list[str] = []
    entries: list[dict[str, object]] = []

    def copy_file(fd: int, before: os.stat_result, output: Path, *, display_path: str = relative_path) -> tuple[str, int]:
        if not stat.S_ISREG(before.st_mode) or not (
            before.st_nlink == 1 or (role != "result" and (before.st_mode & 0o222) == 0)
        ):
            raise DeclaredCandidateIssue("target_root_artifact_type_unsupported", "$artifact", display_path)
        digest = hashlib.sha256()
        size = 0
        os.lseek(fd, 0, os.SEEK_SET)
        with (output.open("xb") if retained_source is None else nullcontext()) as stream:
            while size < before.st_size:
                chunk = os.read(fd, min(1024 * 1024, before.st_size - size))
                if not chunk:
                    break
                if stream is not None:
                    stream.write(chunk)
                digest.update(chunk)
                size += len(chunk)
        if size != before.st_size or _descriptor_stat_identity(before) != _descriptor_stat_identity(os.fstat(fd)):
            raise OwnerConflict("target_root_workspace_changed")
        return digest.hexdigest(), size

    def walk(fd: int, before: os.stat_result, prefix: str, *, verify: bool) -> None:
        key = prefix or "."
        identity = _descriptor_stat_identity(before)
        if verify:
            if states.get(key) != identity:
                raise OwnerConflict("target_root_workspace_changed")
        else:
            states[key] = identity
        from meta_research.owners.research_memory import _valid_portable_asset_path
        portable_names: set[str] = set()
        for name in sorted(os.listdir(fd)):
            if role == "implementation" and name in IMPLEMENTATION_IGNORE_COMPONENTS:
                continue
            path = prefix + "/" + name if prefix else name
            full_rel = f"{relative_path}/{path}"
            portable_key = unicodedata.normalize("NFC", name).casefold()
            if portable_key in portable_names or not _valid_portable_asset_path(path):
                raise DeclaredCandidateIssue("target_implementation_workspace_entry_unsupported", "$artifact", full_rel)
            portable_names.add(portable_key)
            try:
                validate_bundle_relative_path(path)
            except TargetImplementationBundleError as error:
                raise DeclaredCandidateIssue("target_implementation_workspace_entry_unsupported", "$artifact", full_rel) from error
            child, child_info = _open_artifact_component(fd, name, relative_path=full_rel)
            try:
                if stat.S_ISDIR(child_info.st_mode):
                    if not verify:
                        if retained_source is None:
                            (destination / path).mkdir()
                        directories.append(path)
                    walk(child, child_info, path, verify=verify)
                elif stat.S_ISREG(child_info.st_mode):
                    if verify:
                        if states.get(path) != _descriptor_stat_identity(child_info):
                            raise OwnerConflict("target_root_workspace_changed")
                    else:
                        digest, size = copy_file(child, child_info, destination / path, display_path=full_rel)
                        states[path] = _descriptor_stat_identity(child_info)
                        entries.append({"path": path, "sha256": digest, "size": size})
                else:
                    raise DeclaredCandidateIssue("target_root_artifact_type_unsupported", "$artifact", full_rel)
            finally:
                os.close(child)
        if identity != _descriptor_stat_identity(os.fstat(fd)):
            raise OwnerConflict("target_root_workspace_changed")

    try:
        if stat.S_ISREG(info.st_mode):
            digest, size = copy_file(descriptor, info, destination, display_path=relative_path)
            kind, media_type = "file", "application/octet-stream"
        elif stat.S_ISDIR(info.st_mode):
            if retained_source is None:
                destination.mkdir()
            walk(descriptor, info, "", verify=False)
            walk(descriptor, os.fstat(descriptor), "", verify=True)
            entries.sort(key=lambda entry: entry["path"])
            digest = canonical_hash({"kind": "directory", "directories": sorted(directories),
                                     "entries": entries})
            size = sum(entry["size"] for entry in entries)
            kind, media_type = "directory", "application/x-directory"
        else:
            raise DeclaredCandidateIssue("target_root_artifact_type_unsupported", "$artifact", relative_path)
    except OSError as error:
        raise OwnerConflict("target_root_artifact_storage_unavailable") from error
    return _FrozenArtifact(ordinal=ordinal, role=role, declared_relative_path=relative_path,
        artifact_kind=kind, media_type=media_type, content=None, content_hash=digest,
        tree_hash=digest, source_path=destination, source_byte_count=size,
        tree_entries=tuple(entries), tree_directories=tuple(sorted(directories)))


def _open_workspace_artifact(
    root_descriptor: int, relative_path: str
) -> tuple[int, os.stat_result]:
    parts = relative_path.split("/")
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise OwnerConflict("target_root_artifact_path_invalid")
    try:
        descriptor = os.open(
            ".", _directory_open_flags(), dir_fd=root_descriptor
        )
    except OSError as error:
        raise OwnerConflict("target_root_workspace_unavailable") from error
    try:
        for part in parts[:-1]:
            next_descriptor = _open_directory_component(
                descriptor,
                part,
                missing_code="target_root_artifact_missing",
                symlink_code="target_root_artifact_symlink_forbidden",
                invalid_code="target_root_artifact_type_unsupported",
                candidate_issue=True,
                relative_path=relative_path,
            )
            os.close(descriptor)
            descriptor = next_descriptor
        artifact_descriptor, info = _open_artifact_component(
            descriptor, parts[-1], relative_path=relative_path
        )
    except Exception:
        os.close(descriptor)
        raise
    os.close(descriptor)
    return artifact_descriptor, info


def _open_directory_component(
    parent_descriptor: int,
    name: str,
    *,
    missing_code: str,
    symlink_code: str,
    invalid_code: str,
    candidate_issue: bool = False,
    relative_path: str = "$artifact",
) -> int:
    try:
        descriptor = os.open(
            name,
            _directory_open_flags(),
            dir_fd=parent_descriptor,
        )
    except FileNotFoundError as error:
        if candidate_issue:
            raise DeclaredCandidateIssue(
                missing_code, "$artifact", relative_path,
                f"intermediate directory {name!r} is missing",
            ) from error
        raise OwnerConflict(missing_code) from error
    except OSError as error:
        _raise_open_component_error(
            parent_descriptor,
            name,
            error,
            missing_code=missing_code,
            symlink_code=symlink_code,
            invalid_code=invalid_code,
            candidate_issue=candidate_issue,
            relative_path=relative_path,
        )
    try:
        opened = os.fstat(descriptor)
    except OSError as error:
        os.close(descriptor)
        raise OwnerConflict("target_root_artifact_unavailable") from error
    if not stat.S_ISDIR(opened.st_mode):
        os.close(descriptor)
        if candidate_issue:
            raise DeclaredCandidateIssue(
                invalid_code, "$artifact", relative_path,
                f"intermediate component {name!r} is not a directory",
            )
        raise OwnerConflict(invalid_code)
    return descriptor


def _open_artifact_component(
    parent_descriptor: int, name: str, *, relative_path: str | None = None
) -> tuple[int, os.stat_result]:
    display_path = relative_path or name
    try:
        listed = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
    except FileNotFoundError as error:
        raise DeclaredCandidateIssue("target_root_artifact_missing", "$artifact", display_path) from error
    except OSError as error:
        raise OwnerConflict("target_root_artifact_unavailable") from error
    if stat.S_ISLNK(listed.st_mode):
        raise DeclaredCandidateIssue("target_root_artifact_symlink_forbidden", "$artifact", display_path)
    flags = (
        _directory_open_flags()
        if stat.S_ISDIR(listed.st_mode)
        else os.O_RDONLY
        | os.O_CLOEXEC
        | os.O_NOFOLLOW
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        descriptor = os.open(name, flags, dir_fd=parent_descriptor)
    except FileNotFoundError as error:
        raise DeclaredCandidateIssue("target_root_artifact_missing", "$artifact", display_path) from error
    except OSError as error:
        try:
            current = os.stat(
                name, dir_fd=parent_descriptor, follow_symlinks=False
            )
        except FileNotFoundError as missing:
            raise DeclaredCandidateIssue("target_root_artifact_missing", "$artifact", display_path) from missing
        except OSError as unavailable:
            raise OwnerConflict(
                "target_root_artifact_unavailable"
            ) from unavailable
        if stat.S_ISLNK(current.st_mode):
            raise DeclaredCandidateIssue("target_root_artifact_symlink_forbidden", "$artifact", display_path) from error
        if _descriptor_stat_identity(listed) != _descriptor_stat_identity(current):
            raise OwnerConflict("target_root_workspace_changed") from error
        raise OwnerConflict("target_root_artifact_unavailable") from error
    try:
        opened = os.fstat(descriptor)
    except OSError as error:
        os.close(descriptor)
        raise OwnerConflict("target_root_artifact_unavailable") from error
    if _descriptor_stat_identity(listed) != _descriptor_stat_identity(opened):
        os.close(descriptor)
        raise OwnerConflict("target_root_workspace_changed")
    return descriptor, opened


def _raise_open_component_error(
    parent_descriptor: int,
    name: str,
    error: OSError,
    *,
    missing_code: str,
    symlink_code: str,
    invalid_code: str,
    candidate_issue: bool = False,
    relative_path: str = "$artifact",
) -> None:
    def _raise_candidate_or_conflict(code: str, detail: str) -> None:
        if candidate_issue:
            raise DeclaredCandidateIssue(code, "$artifact", relative_path, detail) from error
        raise OwnerConflict(code) from error

    try:
        current = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
    except FileNotFoundError as missing:
        if candidate_issue:
            raise DeclaredCandidateIssue(
                missing_code, "$artifact", relative_path,
                f"intermediate directory {name!r} is missing",
            ) from missing
        raise OwnerConflict(missing_code) from missing
    except OSError as unavailable:
        raise OwnerConflict("target_root_artifact_unavailable") from unavailable
    if stat.S_ISLNK(current.st_mode):
        _raise_candidate_or_conflict(symlink_code, f"intermediate directory {name!r} is a symlink")
    if not stat.S_ISDIR(current.st_mode):
        _raise_candidate_or_conflict(invalid_code, f"intermediate component {name!r} is not a directory")
    raise OwnerConflict("target_root_artifact_unavailable") from error


def _read_stable_regular_file(
    descriptor: int, before: os.stat_result, *, result_document: bool = False,
    relative_path: str = '$artifact', candidate_issue: bool = False,
) -> bytes:
    if not stat.S_ISREG(before.st_mode) or not (
        before.st_nlink == 1 or (not result_document and (before.st_mode & 0o222) == 0)
    ):
        if candidate_issue:
            raise DeclaredCandidateIssue(
                "target_root_artifact_type_unsupported", "$artifact", relative_path,
                "expected an unshared regular file (st_nlink == 1, no hardlinks or special files)",
            )
        raise OwnerConflict("target_root_artifact_type_unsupported")
    if result_document and before.st_size > TARGET_ROOT_MAX_RESULT_DOCUMENT_BYTES:
        raise _result_capacity_issue('$.result_document', before.st_size, 'raw UTF-8 bytes')
    if before.st_size > MAX_ASSET_BYTES:
        if candidate_issue:
            raise DeclaredCandidateIssue(
                "target_root_artifact_too_large", "$artifact", relative_path,
                f"file size {before.st_size} exceeds limit {MAX_ASSET_BYTES}",
            )
        raise OwnerConflict("target_root_artifact_too_large")
    try:
        chunks: list[bytes] = []
        remaining = before.st_size
        while remaining:
            chunk = os.read(descriptor, min(1024 * 1024, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        after = os.fstat(descriptor)
    except OSError as error:
        raise OwnerConflict("target_root_artifact_unavailable", {
            'category': 'storage_service_error', 'path': relative_path,
            'rule': 'stable_file_read', 'os_error': type(error).__name__,
            'correction': 'Restore storage availability and retry acceptance of the preserved research; no experiment rerun is required.',
        }) from error
    content = b"".join(chunks)
    if (
        _descriptor_stat_identity(before) != _descriptor_stat_identity(after)
        or len(content) != before.st_size
    ):
        raise OwnerConflict("target_root_workspace_changed", {
            'category': 'source_changed', 'path': relative_path,
            'rule': 'descriptor_identity_and_exact_bytes_stable_during_read',
            'expected_bytes': before.st_size, 'actual_bytes': len(content),
            'correction': 'Preserve the source evidence, stop concurrent file changes and retry capture from one stable source.',
        })
    return content


def _directory_open_flags() -> int:
    return os.O_RDONLY | os.O_CLOEXEC | os.O_DIRECTORY | os.O_NOFOLLOW


def _descriptor_stat_identity(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_nlink,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
    )


def _decode_result_document_bytes(content: bytes) -> TargetRootResultDocument:
    return _parse_result_document_bytes(content)[0]


@dataclass(frozen=True, slots=True)
class TargetResultDraft:
    """One draft read as bytes, bound to the hash those exact bytes have."""

    raw_sha256: str
    document: TargetRootResultDocument


def _read_result_draft_bytes(root_descriptor: int) -> bytes:
    path = "outputs/result.json"
    try:
        descriptor, info = _open_workspace_artifact(root_descriptor, path)
    except OwnerConflict as error:
        if error.code != "target_root_artifact_missing":
            raise
        raise DeclaredCandidateIssue(error.code, "$.result_document_path", path,
                                     "declared result path does not exist") from error
    try:
        if not stat.S_ISREG(info.st_mode):
            raise DeclaredCandidateIssue("target_root_result_document_invalid",
                "$.result_document_path", path, "expected a regular JSON file")
        return _read_stable_regular_file(descriptor, info, result_document=True,
                                         relative_path=path, candidate_issue=True)
    finally:
        os.close(descriptor)


def read_reserved_target_result_draft_bytes(workspace_root: Path) -> tuple[bytes, str]:
    """Read raw draft bytes and sha256 with the same bounded no-follow path as completion."""
    pinned = _pin_workspace_root("target-result-draft-check", workspace_root)
    try:
        raw = _read_result_draft_bytes(pinned.descriptor)
    finally:
        os.close(pinned.descriptor)
    return raw, hashlib.sha256(raw).hexdigest()


def read_reserved_target_result_draft(workspace_root: Path) -> TargetResultDraft:
    """Read one draft with the same bounded no-follow path as formal completion."""
    raw, raw_sha256 = read_reserved_target_result_draft_bytes(workspace_root)
    return TargetResultDraft(
        raw_sha256=raw_sha256,
        document=_decode_result_document_bytes(raw),
    )


def decode_result_json_bytes(content: bytes) -> object:
    if len(content) > TARGET_ROOT_MAX_RESULT_DOCUMENT_BYTES:
        raise _result_capacity_issue('$.result_document', len(content), 'raw UTF-8 bytes')
    try:
        return json.loads(
            content.decode("utf-8"),
            object_pairs_hook=_exact_json_object,
            parse_constant=_reject_json_constant,
        )
    except (
        UnicodeDecodeError,
        ValueError,
        RecursionError,
        json.JSONDecodeError,
    ) as error:
        if isinstance(error, RecursionError) or 'integer string conversion' in str(error):
            raise DeclaredCandidateIssue("target_root_result_document_too_large", '$', len(content),
                'technical parser capacity exceeded; retain the original result and report the capacity limitation; do not rerun the experiment') from error
        raise DeclaredCandidateIssue("target_root_result_document_invalid", '$', 'result bytes',
            'expected legal UTF-8 JSON without duplicate keys or non-finite numbers: ' + str(error)[:512]) from error


def _parse_result_document_bytes(content: bytes) -> tuple[TargetRootResultDocument, bytes]:
    # The source artifact and its byte hash stay immutable. Only the decoded
    # result document has a derived canonical hash; formatting is not research.
    return _parse_result_document_value(decode_result_json_bytes(content))


def _result_capacity_issue(path, actual, unit):
    return DeclaredCandidateIssue('target_root_result_document_too_large', path, actual,
        f'technical capacity: {actual} {unit}, limit {TARGET_ROOT_MAX_RESULT_DOCUMENT_BYTES}; '
        'retain the complete original result and evidence and report this capacity limitation; '
        'do not truncate values or rerun the experiment')


def _target_root_utf8_size(value: str, *, invalid_code: str) -> int:
    try:
        return len(value.encode("utf-8"))
    except UnicodeError as error:
        raise OwnerConflict(invalid_code) from error


def _decode_result_document_value(value: object) -> TargetRootResultDocument:
    return _parse_result_document_value(value)[0]


def _parse_result_document_value(value: object) -> tuple[TargetRootResultDocument, bytes]:
    validation = validate_target_result_draft_core(
        value,
        max_document_bytes=TARGET_ROOT_MAX_RESULT_DOCUMENT_BYTES,
    )
    if validation.issues:
        from meta_research.errors import ValidationIssueCollector
        collector = ValidationIssueCollector()
        collector.extend(validation.issues)
        rejection = collector.as_stage_rejection(max_items=8)
        primary = validation.issues[0]
        issue = DeclaredCandidateIssue(primary.code, primary.path or "$", None, primary.message or primary.code)
        issue.feedback = canonical_json(rejection)[:4096]
        raise issue
    assert isinstance(value, dict) and validation.encoded is not None
    document = dict(value)
    result = TargetRootResultDocument(
        content_hash=hashlib.sha256(validation.encoded).hexdigest(),
        domain_fields={key: item for key, item in document.items()
                       if key not in TARGET_ROOT_RESULT_DOCUMENT_FIELDS},
        metrics=None,
    )
    return result, validation.encoded


def _exact_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate JSON object key " + repr(key)[:256])
        value[key] = item
    return value


def _reject_json_constant(_value: str) -> object:
    raise ValueError("non-finite JSON number " + _value)


def _entry_from_value(value: object) -> TargetRootCompletionManifestEntry:
    fields = {
        "ordinal",
        "role",
        "declared_relative_path",
        "artifact_kind",
        "media_type",
        "byte_count",
        "content_hash",
        "tree_hash",
        "binding",
    }
    if type(value) is not dict or set(value) not in (fields, fields | {"research_note"}):
        raise ValueError("invalid manifest entry")
    binding_value = value["binding"]
    if type(binding_value) is not dict or set(binding_value) != {
        "asset_ref",
        "version_ref",
        "content_hash",
        "manifest_hash",
        "receipt",
    }:
        raise ValueError("invalid asset binding")
    receipt = _receipt_from_public(binding_value["receipt"])
    entry = TargetRootCompletionManifestEntry(
        ordinal=value["ordinal"],
        role=value["role"],
        declared_relative_path=value["declared_relative_path"],
        artifact_kind=value["artifact_kind"],
        media_type=value["media_type"],
        byte_count=value["byte_count"],
        content_hash=value["content_hash"],
        tree_hash=value["tree_hash"],
        binding=AcceptedAssetBinding(
            asset_ref=binding_value["asset_ref"],
            version_ref=binding_value["version_ref"],
            content_hash=binding_value["content_hash"],
            manifest_hash=binding_value["manifest_hash"],
            receipt=receipt,
        ),
        research_note=value.get("research_note"),
    )
    if (
        type(entry.ordinal) is not int
        or isinstance(entry.ordinal, bool)
        or entry.ordinal < 0
        or entry.role not in TARGET_COMPLETION_ARTIFACT_ROLES
        or type(entry.declared_relative_path) is not str
        or not entry.declared_relative_path
        or entry.artifact_kind not in {"file", "directory"}
        or type(entry.media_type) is not str
        or not entry.media_type
        or type(entry.byte_count) is not int
        or isinstance(entry.byte_count, bool)
        or entry.byte_count < 0
        or len(entry.content_hash) != 64
        or len(entry.tree_hash) != 64
        or entry.binding.content_hash != entry.content_hash
    ):
        raise ValueError("invalid manifest entry")
    return entry


def _receipt_from_public(value: object) -> AcceptanceReceipt:
    if type(value) is not dict or set(value) != {
        "status",
        "issuer",
        "kind",
        "receipt_ref",
        "subject_ref",
        "payload_hash",
    } or value.get("status") != "accepted":
        raise ValueError("invalid receipt")
    fields = ("issuer", "kind", "receipt_ref", "subject_ref", "payload_hash")
    if any(type(value.get(name)) is not str or not value[name] for name in fields):
        raise ValueError("invalid receipt")
    return AcceptanceReceipt(
        issuer=value["issuer"],
        kind=value["kind"],
        receipt_ref=value["receipt_ref"],
        subject_ref=value["subject_ref"],
        payload_hash=value["payload_hash"],
    )


def _receipt(
    issuer: str,
    kind: str,
    receipt_ref: str,
    subject_ref: str,
    bindings: dict[str, object],
) -> AcceptanceReceipt:
    return AcceptanceReceipt(
        issuer=issuer,
        kind=kind,
        receipt_ref=receipt_ref,
        subject_ref=subject_ref,
        payload_hash=canonical_hash(
            {
                "issuer": issuer,
                "kind": kind,
                "receipt_ref": receipt_ref,
                "subject_ref": subject_ref,
                "bindings": bindings,
            }
        ),
    )


__all__ = [
    "AcceptedTargetRootCompletionManifest",
    "RM_TARGET_ROOT_COMPLETION_MANIFEST_RECEIPT_KIND",
    "SQLiteTargetRootCompletionMemoryAuthority",
    "TARGET_ROOT_RG_PENDING_CODE",
    "TargetRootCompletionManifestEntry",
    "TargetRootFinalizationResult",
    "TargetRootGraphAcceptance",
    "TargetRootOwnerRejection",
    "TargetRootResultDocument",
    "TargetRunFinalizer",
]
