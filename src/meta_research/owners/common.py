from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, TypeAlias, cast

if TYPE_CHECKING:
    from meta_research.bundle_protocol import (
        AcceptedMeasurementClosure,
        BundleReport,
        ContentBindingProof,
        FormalPlan,
        ReceiptProof,
        SemanticBarrier,
        TargetLaunchRequest,
    )
    from meta_research.owners.research_graph import (
        EvidenceReuseLeaf,
        TargetLaunchVerification,
    )


OwnerFact: TypeAlias = int | str | bool | None
QUESTION_PROPOSAL_SCHEMA = "meta-research/question-proposal/v1"


@dataclass(frozen=True)
class OwnerSnapshot:
    owner: str
    revision: int
    facts: dict[str, OwnerFact]
    status: str = "ready"

    def as_public_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "revision": self.revision,
            "facts": self.facts,
        }


@dataclass(frozen=True)
class AcceptanceReceipt:
    issuer: str
    kind: str
    receipt_ref: str
    subject_ref: str
    payload_hash: str

    def as_public_dict(self) -> dict[str, str]:
        return {
            "status": "accepted",
            "issuer": self.issuer,
            "kind": self.kind,
            "receipt_ref": self.receipt_ref,
            "subject_ref": self.subject_ref,
            "payload_hash": self.payload_hash,
        }


@dataclass(frozen=True)
class AcceptedTargetCommitTransition:
    """RG-authenticated post-commit/pre-handoff Target frontier state."""

    target_ref: str
    target_run_ref: str
    execution_attempt_ref: str
    execution_fence_ref: str
    target_commit_ref: str
    target_execution_closure_ref: str
    canonical_terminal: AcceptedMeasurementClosure
    issuer_receipt: AcceptanceReceipt


@dataclass(frozen=True)
class VerifiedBundleReportReceipt:
    """AR-authenticated report plus the exact Owner facts it was closed over."""

    report_ref: str
    request_ref: str
    run_ref: str
    attempt_ref: str
    fence_ref: str
    formal_plan_ref: str
    plan_document_hash: str
    formal_plan_content_receipt: AcceptanceReceipt
    formal_plan_projection_digest: str | None
    formal_plan_projection_receipt: AcceptanceReceipt | None
    completion_contract_hash: str | None
    formal_plan_briefs_hash: str | None
    target_graph_ref: str | None
    target_graph_generation: int | None
    target_set_hash: str | None
    coverage_hash: str | None
    target_graph_receipt: AcceptanceReceipt | None
    target_refs: tuple[str, ...]
    notice_refs: tuple[str, ...]
    handoff_manifest_refs: tuple[str, ...]
    accepted_measurement_closures: tuple["AcceptedMeasurementClosure", ...]
    target_commit_receipts: tuple[AcceptanceReceipt, ...]
    report: "BundleReport"
    report_hash: str
    receipt: AcceptanceReceipt


@dataclass(frozen=True)
class VerifiedBundleReportDispositionReceipt:
    """AE-authenticated, non-advancing BundleReport disposition fact."""

    disposition_ref: str
    request_ref: str
    cycle_ref: str
    epoch: int
    quest_ref: str
    question_ref: str
    run_ref: str
    report_ref: str
    report_hash: str
    disposition: str
    status: str
    next_stage: str
    next_epoch: int
    receipt: AcceptanceReceipt


@dataclass(frozen=True)
class AcceptedAssetBinding:
    """Exact immutable RM AssetVersion binding consumed across Owner seams."""

    asset_ref: str
    version_ref: str
    content_hash: str
    manifest_hash: str
    receipt: AcceptanceReceipt

    def as_dict(self) -> dict[str, object]:
        return {
            "asset_ref": self.asset_ref,
            "version_ref": self.version_ref,
            "content_hash": self.content_hash,
            "manifest_hash": self.manifest_hash,
            "receipt": self.receipt.as_public_dict(),
        }


class AssetBindingVerifier(Protocol):
    def verify_asset_receipt(
        self,
        *,
        asset_ref: str,
        version_ref: str,
        content_hash: str,
        manifest_hash: str,
        receipt: AcceptanceReceipt,
    ) -> None: ...

    def verify_asset_binding(
        self,
        *,
        asset_ref: str,
        version_ref: str,
        content_hash: str,
        manifest_hash: str,
        receipt: AcceptanceReceipt,
    ) -> None: ...



    def verify_plan_evidence_binding(
        self,
        *,
        asset_ref: str,
        version_ref: str,
        content_hash: str,
        manifest_hash: str,
        target_commit_root_ref: str,
        provenance_closure_refs: tuple[str, ...],
        capabilities: tuple[str, ...],
        receipt: AcceptanceReceipt,
        require_current: bool = True,
    ) -> None: ...


class EvidenceRefVerifier(Protocol):
    def query_evidence_reference_state(
        self, quest_ref: str
    ) -> tuple[int, tuple[str, ...]]: ...

    def verify_evidence_refs(
        self,
        *,
        quest_ref: str,
        version_refs: tuple[str, ...],
        expected_reference_revision: int | None = None,
        require_current: bool = False,
    ) -> None: ...

    def assert_evidence_state(
        self,
        *,
        quest_ref: str,
        version_refs: tuple[str, ...],
        expected_reference_revision: int,
    ) -> None: ...

    def verify_plan_evidence_catalog(
        self,
        *,
        quest_ref: str,
        evidence_catalog: list[dict[str, object]],
        expected_reference_revision: int,
        require_current: bool = True,
        require_complete: bool = True,
        selected_evidence_refs: frozenset[str] | None = None,
    ) -> None: ...

    def resolve_plan_evidence_reuse_leaves(
        self,
        *,
        quest_ref: str,
        accepted_formal_plan: AcceptedFormalPlanBinding,
    ) -> tuple["EvidenceReuseLeaf", ...]: ...

    def resolve_reasoning_target_evidence_leaves(
        self,
        *,
        quest_ref: str,
        target_commit_refs: tuple[str, ...],
    ) -> tuple["EvidenceReuseLeaf", ...]: ...


class AssetReferenceReader(Protocol):
    def query_asset_reference_revision(self) -> int: ...

    def query_asset_references(self, version_ref: str) -> tuple[str, ...]: ...

    def query_asset_reference_state(
        self, version_ref: str
    ) -> tuple[int, tuple[str, ...]]: ...


@dataclass(frozen=True)
class AcceptedQuestionBinding:
    """Exact cross-Owner input frozen into a Stage invocation.

    The binding deliberately carries only stable identities and issuer receipts.
    Question content remains opaque data supplied separately by Research Memory.
    """

    initialization_id: str
    quest_ref: str
    question_ref: str
    content_ref: str
    content_hash: str
    schema_ref: str
    content_receipt: AcceptanceReceipt
    question_receipt: AcceptanceReceipt

    def as_dict(self) -> dict[str, object]:
        return {
            "initialization_id": self.initialization_id,
            "quest_ref": self.quest_ref,
            "question_ref": self.question_ref,
            "content_ref": self.content_ref,
            "content_hash": self.content_hash,
            "schema_ref": self.schema_ref,
            "content_receipt": self.content_receipt.as_public_dict(),
            "question_receipt": self.question_receipt.as_public_dict(),
        }


class AcceptedQuestionBindingVerifier(Protocol):
    def verify_accepted_question_binding(
        self, binding: AcceptedQuestionBinding
    ) -> None: ...


@dataclass(frozen=True)
class AcceptedIdeaSetBinding:
    """Exact accepted IdeaSet closure consumed by Plan.

    The complete immutable IdeaSet remains data. Its RM, RG, and AE receipts
    independently prove content acceptance, domain acceptance, and stage
    advancement; none substitutes for another.
    """

    outcome_ref: str
    content_ref: str
    payload_hash: str
    outcome_hash: str
    content_receipt: AcceptanceReceipt
    outcome_receipt: AcceptanceReceipt
    stage_commit_ref: str
    stage_commit_receipt: AcceptanceReceipt
    idea_set: dict[str, object]
    outcome_kind: str = "idea_set"

    def as_dict(self) -> dict[str, object]:
        return {
            "outcome_ref": self.outcome_ref,
            "outcome_kind": self.outcome_kind,
            "content_ref": self.content_ref,
            "payload_hash": self.payload_hash,
            "outcome_hash": self.outcome_hash,
            "content_receipt": self.content_receipt.as_public_dict(),
            "outcome_receipt": self.outcome_receipt.as_public_dict(),
            "stage_commit_ref": self.stage_commit_ref,
            "stage_commit_receipt": self.stage_commit_receipt.as_public_dict(),
            "idea_set": self.idea_set,
        }


@dataclass(frozen=True)
class AcceptedFormalPlanBinding:
    """Exact immutable FormalPlan closure consumed by Bundle.

    RM content, RG acceptance, and AE advancement remain independent facts.
    Carrying all three receipts prevents Bundle from silently switching to a
    newer PlanDocument or treating one Owner's acceptance as another's.
    """

    formal_plan_ref: str
    content_ref: str
    plan_document_hash: str
    answer_contract_hash: str | None = None
    content_receipt: AcceptanceReceipt = None  # type: ignore[assignment]
    formal_plan_receipt: AcceptanceReceipt = None  # type: ignore[assignment]
    stage_commit_ref: str = ""
    stage_commit_receipt: AcceptanceReceipt = None  # type: ignore[assignment]
    plan_document: dict[str, object] = None  # type: ignore[assignment]

    def as_dict(self) -> dict[str, object]:
        return {
            "formal_plan_ref": self.formal_plan_ref,
            "content_ref": self.content_ref,
            "plan_document_hash": self.plan_document_hash,
            "answer_contract_hash": self.answer_contract_hash,
            "content_receipt": self.content_receipt.as_public_dict(),
            "formal_plan_receipt": self.formal_plan_receipt.as_public_dict(),
            "stage_commit_ref": self.stage_commit_ref,
            "stage_commit_receipt": self.stage_commit_receipt.as_public_dict(),
            "plan_document": self.plan_document,
        }


@dataclass(frozen=True)
class VerifiedStageRunRequestBinding:
    request_ref: str
    cycle_ref: str
    epoch: int
    accepted_question: AcceptedQuestionBinding
    context_pack_ref: str
    context_pack_hash: str
    context_pack: dict[str, object]
    receipt: AcceptanceReceipt
    accepted_idea_set: AcceptedIdeaSetBinding | None = None
    accepted_formal_plan: AcceptedFormalPlanBinding | None = None


class BundleConfirmationVerifier(Protocol):
    def verify_bundle_confirmation(
        self,
        *,
        initialization_id: str,
        draft_revision: int,
        draft_hash: str,
        proposal_ref: str,
        proposal_hash: str,
        preview_ref: str,
        preview_hash: str,
        receipt: AcceptanceReceipt,
    ) -> None: ...


class ManualQuestionConfirmationVerifier(Protocol):
    """Verify one exact HC-owned ManualCreation Proposal confirmation."""

    def verify_manual_question_confirmation(
        self,
        *,
        context_ref: str,
        quest_ref: str,
        parent_question_ref: str,
        proposal_ref: str,
        proposal_hash: str,
        content_hash: str,
        receipt: AcceptanceReceipt,
    ) -> None: ...


class LiteratureSnapshotVerifier(Protocol):
    def verify_literature_snapshot_binding(
        self,
        *,
        snapshot_ref: str,
        snapshot_hash: str,
        initialization_id: str,
        draft_revision: int,
        draft_hash: str,
        receipt: AcceptanceReceipt | None = None,
        creation_context_kind: str = "quest_initialization",
        creation_context_ref: str | None = None,
        quest_ref: str | None = None,
    ) -> None: ...


class QuestReceiptVerifier(Protocol):
    def verify_quest_receipt(
        self,
        *,
        initialization_id: str,
        quest_ref: str,
        proposal_ref: str,
        proposal_hash: str,
        confirmation_ref: str,
        receipt: AcceptanceReceipt,
    ) -> None: ...


class QuestionContentReceiptVerifier(Protocol):
    def verify_question_content_receipt(
        self,
        *,
        initialization_id: str,
        content_ref: str,
        content_hash: str,
        schema_ref: str,
        proposal_ref: str,
        proposal_hash: str,
        confirmation_ref: str,
        receipt: AcceptanceReceipt,
    ) -> None: ...

    def verify_manual_question_content_receipt(
        self,
        *,
        context_ref: str,
        quest_ref: str,
        parent_question_ref: str,
        content_ref: str,
        content_hash: str,
        schema_ref: str,
        proposal_ref: str,
        proposal_hash: str,
        confirmation_ref: str,
        confirmation_hash: str,
        receipt: AcceptanceReceipt,
    ) -> None: ...


class RootQuestionReceiptVerifier(Protocol):
    def verify_root_question_receipt(
        self,
        *,
        initialization_id: str,
        quest_ref: str,
        question_ref: str,
        receipt: AcceptanceReceipt,
    ) -> None: ...

    def verify_question_receipt(
        self,
        *,
        context_ref: str,
        quest_ref: str,
        question_ref: str,
        parent_question_ref: str | None,
        receipt: AcceptanceReceipt,
    ) -> None: ...


class StageRunRequestVerifier(Protocol):
    def verify_stage_run_request(
        self,
        *,
        request_ref: str,
        cycle_ref: str,
        epoch: int,
        context_pack_ref: str,
        context_pack_hash: str,
        receipt: AcceptanceReceipt,
    ) -> None: ...

    def verify_current_stage_run_request(
        self,
        *,
        request_ref: str,
        cycle_ref: str,
        epoch: int,
        context_pack_ref: str,
        context_pack_hash: str,
        receipt: AcceptanceReceipt,
    ) -> None: ...

    def verify_idea_stage_request_binding(
        self,
        *,
        request_ref: str,
        accepted_question: AcceptedQuestionBinding,
        context_pack_ref: str,
    ) -> VerifiedStageRunRequestBinding: ...

    def verify_plan_stage_request_binding(
        self,
        *,
        request_ref: str,
        accepted_question: AcceptedQuestionBinding,
        accepted_idea_set: AcceptedIdeaSetBinding,
        context_pack_ref: str,
    ) -> VerifiedStageRunRequestBinding: ...

    def query_verified_plan_stage_request(
        self,
        *,
        request_ref: str,
        context_pack_ref: str,
    ) -> VerifiedStageRunRequestBinding: ...

    def verify_bundle_stage_request_binding(
        self,
        *,
        request_ref: str,
        accepted_question: AcceptedQuestionBinding,
        accepted_formal_plan: AcceptedFormalPlanBinding,
        context_pack_ref: str,
    ) -> VerifiedStageRunRequestBinding: ...

    def query_verified_bundle_stage_request(
        self,
        *,
        request_ref: str,
        context_pack_ref: str,
    ) -> VerifiedStageRunRequestBinding: ...

    def query_reasoning_stage_entry_assets(
        self,
        *,
        source_cycle_ref: str,
        target_question_ref: str,
        entry_stage: str,
        typed_skip_basis_refs_by_stage: dict[str, list[str]],
    ) -> tuple[
        AcceptedIdeaSetBinding | None,
        AcceptedFormalPlanBinding | None,
    ]: ...


class DeepFetchRunRequestVerifier(Protocol):
    def query_deepfetch_acquisition_binding(
        self, request_ref: str
    ) -> dict[str, str] | None: ...

    def query_autonomous_deepfetch_request_state(
        self, request_ref: str
    ) -> dict[str, object] | None: ...

    def verify_deepfetch_run_request(
        self,
        *,
        request_ref: str,
        initialization_id: str,
        correlation_ref: str,
        draft_revision: int,
        draft_hash: str,
        scope_hash: str,
        material_bindings_hash: str,
        resource_envelope_ref: str,
        resource_envelope_hash: str,
        acquisition_session_ref: str,
        acquisition_config_hash: str,
        acquisition_runtime_binding_hash: str,
        result_route: str,
        receipt: AcceptanceReceipt,
        require_active: bool = False,
        creation_context_kind: str = "quest_initialization",
        creation_context_ref: str | None = None,
        context_generation: int | None = None,
        quest_ref: str | None = None,
        parent_question_ref: str | None = None,
        context_basis_hash: str | None = None,
    ) -> None: ...


class AttemptExecutionReceiptVerifier(Protocol):
    def verify_attempt_execution_receipt(
        self,
        *,
        request_ref: str,
        run_ref: str,
        attempt_ref: str,
        fence_ref: str,
        submission_ref: str,
        payload_hash: str,
        receipt: AcceptanceReceipt,
    ) -> str: ...

    def verify_bundle_target_proposal_receipt(
        self,
        *,
        proposal_ref: str,
        run_ref: str,
        attempt_ref: str | None = None,
        fence_ref: str | None = None,
        graph_ref: str,
        base_generation: int,
        base_head_receipt: AcceptanceReceipt,
        proposal_hash: str,
        receipt: AcceptanceReceipt,
        require_checkpoint_current: bool = False,
    ) -> dict[str, str]: ...

    def verify_deepfetch_execution_receipt(
        self,
        *,
        request_ref: str,
        run_ref: str,
        attempt_ref: str,
        fence_ref: str,
        result_hash: str,
        receipt: AcceptanceReceipt,
    ) -> None: ...



class IdeaContentReceiptVerifier(Protocol):
    def verify_idea_content_receipt(
        self,
        *,
        request_ref: str,
        submission_ref: str,
        content_ref: str,
        payload_hash: str,
        outcome_hash: str,
        reviewed_draft_hash: str,
        review_hash: str,
        receipt: AcceptanceReceipt,
    ) -> None: ...


class PlanContentReceiptVerifier(Protocol):
    def verify_plan_content_receipt(
        self,
        *,
        request_ref: str,
        submission_ref: str,
        content_ref: str,
        payload_hash: str,
        plan_hash: str,
        reviewed_draft_hash: str,
        review_hash: str,
        receipt: AcceptanceReceipt,
    ) -> dict[str, object]: ...



class IdeaOutcomeDecisionVerifier(Protocol):
    def verify_accepted_idea_set_binding(
        self, binding: AcceptedIdeaSetBinding, *, quest_ref: str | None = None
    ) -> None: ...

    def verify_idea_outcome_decision(
        self,
        *,
        request_ref: str,
        submission_ref: str | None,
        decision: str,
        outcome_ref: str | None,
        receipt: AcceptanceReceipt,
        outcome_kind: str | None = None,
    ) -> None: ...


class FormalPlanDecisionVerifier(Protocol):
    def verify_formal_plan_decision(
        self,
        *,
        request_ref: str,
        submission_ref: str | None,
        decision: str,
        formal_plan_ref: str | None,
        receipt: AcceptanceReceipt,
    ) -> None: ...


class ReasoningOutcomeDecisionVerifier(Protocol):
    """RG decision seam consumed by AR for one Reasoning Attempt."""

    def verify_reasoning_scientific_decision(
        self,
        request_ref: str,
        submission_ref: str | None,
        decision: str,
        outcome_ref: str | None,
        receipt: AcceptanceReceipt,
        *,
        checkpoint_ref: str | None = None,
    ) -> None: ...

    def verify_reasoning_outcome_decision(
        self,
        *,
        request_ref: str,
        submission_ref: str | None,
        decision: str,
        outcome_ref: str | None,
        receipt: AcceptanceReceipt,
    ) -> None: ...

    def query_reasoning_transition_binding(
        self,
        *,
        outcome_ref: str,
        receipt: AcceptanceReceipt,
    ) -> dict[str, object]: ...

    def query_reasoning_next_cycle_target(
        self,
        *,
        outcome_ref: str,
        receipt: AcceptanceReceipt,
    ) -> dict[str, object] | None: ...

    def query_current_quest_goal_revision(
        self, quest_ref: str
    ) -> dict[str, object] | None: ...

    def verify_quest_goal_revision(
        self, binding: dict[str, object]
    ) -> None: ...

    def verify_current_quest_goal_revision(
        self, binding: dict[str, object]
    ) -> None: ...

    def query_reasoning_research_context(
        self, *, quest_ref: str, question_ref: str
    ) -> dict[str, object] | None: ...

    def verify_reasoning_research_context(
        self, binding: dict[str, object]
    ) -> None: ...


class QuestionLiteratureRevisionVerifier(Protocol):
    """RM current-revision seam used by AE at Reasoning request issuance."""

    def query_current_question_literature_revision(
        self, question_ref: str
    ) -> dict[str, object] | None: ...

    def verify_question_literature_revision(
        self, binding: dict[str, object]
    ) -> None: ...


class BundleReportEvidenceVerifier(Protocol):
    """RG verification seam consumed by AR and independently by AE."""

    def verify_formal_plan_content_acceptance(
        self,
        *,
        formal_plan_ref: str,
        plan_document_hash: str,
        receipt: AcceptanceReceipt,
    ) -> None: ...

    def query_bundle_report_contract(
        self,
        *,
        request_ref: str,
        run_ref: str,
        graph_ref: str,
        head_receipt: AcceptanceReceipt,
        formal_plan_content_receipt: AcceptanceReceipt,
        formal_plan_projection_receipt: AcceptanceReceipt,
    ) -> dict[str, object]: ...

    def verify_bundle_report_target_commits(
        self,
        *,
        graph_ref: str,
        closures: tuple["AcceptedMeasurementClosure", ...],
        receipts: tuple[AcceptanceReceipt, ...] | None,
        head_receipt: AcceptanceReceipt,
    ) -> tuple[AcceptanceReceipt, ...]: ...

    def verify_bundle_report_semantic_barriers(
        self,
        *,
        graph_ref: str,
        barriers: tuple[tuple[str, "SemanticBarrier"], ...],
    ) -> tuple[AcceptanceReceipt, ...]: ...


class BundleReportReceiptVerifier(Protocol):
    """AR report receipt seam; verification returns its frozen evidence set."""

    def verify_bundle_report_receipt(
        self,
        *,
        report_ref: str,
        receipt: AcceptanceReceipt,
        expected_disposition: str | None = None,
    ) -> VerifiedBundleReportReceipt: ...


class BundleReportDispositionReceiptVerifier(Protocol):
    """AE issuer seam used by AR for the exact replan retirement effect."""

    def verify_bundle_report_disposition_receipt(
        self,
        *,
        disposition_ref: str,
        receipt: AcceptanceReceipt,
        expected_disposition: str | None = None,
    ) -> VerifiedBundleReportDispositionReceipt: ...


class AcceptedFormalPlanBindingVerifier(Protocol):
    def verify_accepted_formal_plan_binding(
        self, binding: AcceptedFormalPlanBinding
    ) -> None: ...


class TargetGraphReceiptVerifier(Protocol):
    def verify_target_graph_receipt(
        self,
        *,
        request_ref: str,
        run_ref: str,
        graph_ref: str,
        receipt: AcceptanceReceipt,
        require_current: bool = False,
        require_complete: bool = False,
    ) -> dict[str, object]: ...

    def verify_target_launch_request(
        self, request: "TargetLaunchRequest"
    ) -> "TargetLaunchVerification": ...

    def read_target_launch_authority(
        self, target_ref: str
    ) -> tuple["TargetLaunchRequest", "TargetLaunchVerification"]: ...

    def query_target_frontier_commit_transition(
        self, target_ref: str
    ) -> AcceptedTargetCommitTransition | None: ...

    def verify_target_spec_content_receipt(
        self,
        *,
        target_ref: str,
        binding: "ContentBindingProof",
        receipt: "ReceiptProof",
        require_uncommitted: bool = False,
    ) -> None: ...

    def verify_target_candidate_projection_receipt(
        self,
        *,
        target_ref: str,
        binding: "ContentBindingProof",
        receipt: "ReceiptProof",
        require_uncommitted: bool = False,
    ) -> None: ...

    def verify_bundle_dispatch_frontier(
        self,
        *,
        request_ref: str,
        run_ref: str,
        graph_ref: str,
        frontier: tuple[dict[str, object], ...],
        allow_legacy_high_risk: bool = True,
        strategy_revision: bool = False,
        replan_source_commit_refs: tuple[str, ...] | None = None,
        replan_head: tuple[int, str, str] | None = None,
    ) -> None: ...


class TargetCommitReceiptVerifier(Protocol):
    def verify_target_commit_set(
        self,
        *,
        graph_ref: str,
        receipts: tuple[AcceptanceReceipt, ...],
        head_receipt: AcceptanceReceipt | None = None,
    ) -> None: ...


class RunCompletionReceiptVerifier(Protocol):
    def verify_run_completion_receipt(
        self,
        *,
        request_ref: str,
        run_ref: str,
        attempt_ref: str | None,
        outcome_ref: str,
        receipt: AcceptanceReceipt,
    ) -> None: ...


class OwnerConflict(RuntimeError):
    """An idempotent Owner command was replayed with different semantics."""

    def __init__(self, code: str, details: dict[str, object] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.details = details


def canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def canonical_hash(value: object) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def decoded_object(value: str) -> dict[str, object]:
    decoded = json.loads(value)
    if not isinstance(decoded, dict):
        raise ValueError("stored value is not a JSON object")
    return cast(dict[str, object], decoded)


BASE36_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"
SHORT_REF_SUFFIX_LEN = 12
_BASE36_MOD = 36**SHORT_REF_SUFFIX_LEN


def encode_base36(number: int, *, width: int = SHORT_REF_SUFFIX_LEN) -> str:
    """Encode a non-negative integer as fixed-width lowercase Base36."""
    if number < 0:
        raise ValueError("base36_negative")
    if width < 1:
        raise ValueError("base36_width_invalid")
    chars: list[str] = []
    value = number
    while value:
        value, rem = divmod(value, 36)
        chars.append(BASE36_ALPHABET[rem])
    encoded = "".join(reversed(chars)) or "0"
    if len(encoded) > width:
        encoded = encoded[-width:]
    return encoded.rjust(width, "0")


def random_base36(width: int = SHORT_REF_SUFFIX_LEN) -> str:
    """Generate a cryptographically uniform lowercase Base36 token."""
    if width < 1:
        raise ValueError("base36_width_invalid")
    return "".join(secrets.choice(BASE36_ALPHABET) for _ in range(width))


def short_ref_from_hash(
    prefix: str, digest_hex: str, *, width: int = SHORT_REF_SUFFIX_LEN
) -> str:
    """Deterministically project a hex digest onto `<prefix>_<width lowercase base36>`."""
    modulus = _BASE36_MOD if width == SHORT_REF_SUFFIX_LEN else 36**width
    return f"{prefix}_{encode_base36(int(digest_hex, 16) % modulus, width=width)}"


def deterministic_short_ref(
    prefix: str, value: object, *, width: int = SHORT_REF_SUFFIX_LEN
) -> str:
    """Deterministically derive a replay-stable `<prefix>_<12 lowercase base36>` ref."""
    return short_ref_from_hash(prefix, canonical_hash(value), width=width)


def is_safe_workspace_dirname(name: object) -> bool:
    """Minimal path-safety guard for single-segment workspace directory names."""
    from pathlib import Path

    return (
        isinstance(name, str)
        and 1 <= len(name) <= 96
        and name != "."
        and ".." not in name
        and "/" not in name
        and "\\" not in name
        and "\x00" not in name
        and Path(name).name == name
    )


def new_ref(prefix: str) -> str:
    return f"{prefix}_{random_base36(SHORT_REF_SUFFIX_LEN)}"


def accepted_idea_set_binding_from_public(
    value: dict[str, object],
) -> AcceptedIdeaSetBinding:
    """Decode public lineage; the receiving Owner still verifies its authority."""

    expected_fields = {
        "outcome_ref",
        "outcome_kind",
        "content_ref",
        "payload_hash",
        "outcome_hash",
        "content_receipt",
        "outcome_receipt",
        "stage_commit_ref",
        "stage_commit_receipt",
        "idea_set",
    }
    try:
        idea_set = value["idea_set"]
        if set(value) != expected_fields or not isinstance(idea_set, dict):
            raise TypeError("accepted_idea_set")
        refs = {
            field: value[field]
            for field in (
                "outcome_ref",
                "content_ref",
                "payload_hash",
                "outcome_hash",
                "stage_commit_ref",
            )
        }
        if any(not isinstance(item, str) or not item for item in refs.values()):
            raise TypeError("accepted_idea_set")
        binding = AcceptedIdeaSetBinding(
            outcome_ref=cast(str, refs["outcome_ref"]),
            outcome_kind=str(value["outcome_kind"]),
            content_ref=cast(str, refs["content_ref"]),
            payload_hash=cast(str, refs["payload_hash"]),
            outcome_hash=cast(str, refs["outcome_hash"]),
            content_receipt=acceptance_receipt_from_public(
                value["content_receipt"]
            ),
            outcome_receipt=acceptance_receipt_from_public(
                value["outcome_receipt"]
            ),
            stage_commit_ref=cast(str, refs["stage_commit_ref"]),
            stage_commit_receipt=acceptance_receipt_from_public(
                value["stage_commit_receipt"]
            ),
            idea_set=idea_set,
        )
    except (KeyError, TypeError, ValueError) as error:
        raise OwnerConflict("accepted_idea_set_lineage_invalid") from error
    if binding.as_dict() != value:
        raise OwnerConflict("accepted_idea_set_lineage_invalid")
    return binding


def acceptance_receipt_from_public(value: object) -> AcceptanceReceipt:
    """Decode the exact public receipt shape without asserting issuer trust."""

    expected_fields = {
        "status",
        "issuer",
        "kind",
        "receipt_ref",
        "subject_ref",
        "payload_hash",
    }
    if (
        not isinstance(value, dict)
        or set(value) != expected_fields
        or value.get("status") != "accepted"
        or any(
            not isinstance(value.get(field), str) or not value.get(field)
            for field in expected_fields - {"status"}
        )
    ):
        raise TypeError("receipt")
    return AcceptanceReceipt(
        issuer=cast(str, value["issuer"]),
        kind=cast(str, value["kind"]),
        receipt_ref=cast(str, value["receipt_ref"]),
        subject_ref=cast(str, value["subject_ref"]),
        payload_hash=cast(str, value["payload_hash"]),
    )
