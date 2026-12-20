from __future__ import annotations

from meta_research.resource_preparation import resource_preparation, prepared_resource

from meta_research.idea_skill import (
    stage_operation_input,
    stage_provider_correction_prompt,
    stage_replacement_prompt,
)
from meta_research.context_presentation import stage_context_json, stage_position_prompt, STAGE_CONTEXT_DELIVERY_GUIDANCE

from dataclasses import dataclass, replace
from importlib.resources import files
import json
from pathlib import Path
import subprocess
from typing import Callable, Protocol, cast

from meta_research.codex_runtime import (
    CODEX_MODEL_REF,
    CODEX_REASONING_EFFORT_BINDING,
)
from meta_research.idea_contract import DISPOSITION_ACTIONS, REVIEW_CATEGORIES
from meta_research.idea_skill import (
    CodexIdeaSkillAdapter,
    IdeaSkillUnavailable,
    _CODEX_TRANSPORT_DECODE_FAILURE_KEY,
    _DISABLED_CODEX_FEATURES,
    _compile_codex_output_schema,
    _codex_harness_manifest,
    _file_sha256,
    _shared_codex_adapter_source_hash,
)
from meta_research.owners.agent_runtime import PlanRuntimeBinding
from meta_research.owners.common import canonical_hash, canonical_json
from meta_research.research_guidance import (
    BINDING_SKILLS_ROOT, SHARED_REFERENCE_PATHS, shared_reference_resources,
    cycle_role_instructions, cycle_role_skill_text, prepare_cycle_role_resources,
    role_skill_source,
)
from meta_research.plan_contract import (
    MAX_PLAN_EVIDENCE_REFS,
    MAX_PLAN_EXPERIMENT_BRIEFS,
    MAX_PLAN_OBLIGATIONS,
    MAX_PLAN_WORK_BRIEFS,
    PLAN_DOCUMENT_SCHEMA_REF,
    PLAN_REVIEW_SCHEMA_REF,
    PLAN_TEXT_MAX_CHARS,
    PlanContractError,
    material_plan_hash,
    validate_plan_context_pack,
    validate_plan_document,
    validate_plan_review,
)
from meta_research.provider_supervisor import transport_key_hash
from meta_research.runtime_binding_compatibility import plan_bindings_compatible
from meta_research.root_capabilities import merge_root_capability_bindings
from meta_research.quest_drafting import (
    PROVIDER_RESULT_MAX_BYTES,
    PROVIDER_STREAM_MAX_BYTES,
)


PlanSkillContractError = PlanContractError
PlanSkillUnavailable = IdeaSkillUnavailable


class RecoverablePlanSkillCandidateError(PlanSkillContractError):
    """A completed Plan candidate failed its content/result contract."""


@dataclass(frozen=True)
class PlanSkillRequest:
    stage_request_ref: str
    cycle_ref: str
    question_ref: str
    idea_set_ref: str
    context_pack_ref: str
    context_pack_hash: str
    context_pack: dict[str, object]
    accepted_question_content: dict[str, object]
    accepted_idea_set: dict[str, object]
    root_session_ref: str
    submission_revision: int
    runtime_binding: PlanRuntimeBinding
    native_replacement_context: dict[str, object] | None = None
    native_session_ref: str | None = None
    predecessor_submission_ref: str | None = None
    owner_rejection_receipt_ref: str | None = None
    owner_rejection_kind: str | None = None
    owner_feedback: tuple[str, ...] = ()
    job_ref: str | None = None
    run_ref: str | None = None
    attempt_ref: str | None = None
    fence_ref: str | None = None
    replayable_primary_attempts: tuple[tuple[str, str, int], ...] = ()
    rg_overview: dict[str, object] | None = None
    provider_feedback: dict[str, object] | None = None


@dataclass(frozen=True)
class PlanSkillDraft:
    draft: dict[str, object]
    primary_session_ref: str
    adapter_kind: str


@dataclass(frozen=True)
class PlanSkillResult:
    reviewed_draft: dict[str, object]
    final_plan: dict[str, object]
    primary_session_ref: str
    review_mode: str
    reviewer_agent_ref: str | None
    adapter_kind: str


class PlanSkillProvider(Protocol):
    def runtime_binding(self) -> PlanRuntimeBinding: ...

    def generate_draft(self, request: PlanSkillRequest) -> PlanSkillDraft: ...

    def finalize_draft(
        self, request: PlanSkillRequest, draft: PlanSkillDraft
    ) -> PlanSkillResult: ...

    def execute(self, request: PlanSkillRequest) -> PlanSkillResult: ...

    def reconcile_cancelled_job(self, job_ref: str) -> bool: ...


def validate_plan_skill_draft(
    request: PlanSkillRequest, result: PlanSkillDraft
) -> str:
    """Validate the primary Plan checkpoint through the public Skill seam."""

    evidence_by_ref, evidence_revision = _validate_request(request)
    _validate_result_identity(
        request,
        primary_session_ref=result.primary_session_ref,
        reviewer_agent_ref=None,
        adapter_kind=result.adapter_kind,
    )
    try:
        return _validate_document(
            request,
            result.draft,
            evidence_by_ref=evidence_by_ref,
            evidence_revision=evidence_revision,
        )
    except PlanSkillContractError as error:
        raise RecoverablePlanSkillCandidateError(
            str(error),
            detail_path=error.detail_path,
            diagnostic=error.diagnostic,
            issues=error.issues,
        ) from error


def validate_plan_skill_result(
    request: PlanSkillRequest,
    result: PlanSkillResult,
    *,
    predecessor_material_plan_hash: str | None = None,
) -> tuple[str, str, str]:
    """Validate a complete primary/reviewer result and return its three hashes."""

    evidence_by_ref, evidence_revision = _validate_request(request)
    _validate_result_identity(
        request,
        primary_session_ref=result.primary_session_ref,
        reviewer_agent_ref=result.reviewer_agent_ref,
        adapter_kind=result.adapter_kind,
    )
    if (
        result.review_mode != "advisory_unobserved"
        or result.reviewer_agent_ref is not None
    ):
        raise RecoverablePlanSkillCandidateError("plan_review_mode_invalid")

    try:
        draft_hash = _validate_document(
            request,
            result.reviewed_draft,
            evidence_by_ref=evidence_by_ref,
            evidence_revision=evidence_revision,
        )
        final_hash = _validate_document(
            request,
            result.final_plan,
            evidence_by_ref=evidence_by_ref,
            evidence_revision=evidence_revision,
        )
    except PlanSkillContractError as error:
        raise RecoverablePlanSkillCandidateError(
            str(error),
            detail_path=error.detail_path,
            diagnostic=error.diagnostic,
            issues=error.issues,
        ) from error

    feedback_revision = request.owner_rejection_kind is not None
    if request.owner_rejection_kind not in {None, "domain", "completion"}:
        raise PlanSkillContractError("owner_feedback_lineage_incomplete")
    if feedback_revision != (request.predecessor_submission_ref is not None) or (
        feedback_revision != (request.owner_rejection_receipt_ref is not None)
    ):
        raise PlanSkillContractError("owner_feedback_lineage_incomplete")
    if feedback_revision:
        if not request.owner_feedback:
            raise PlanSkillContractError("owner_feedback_missing")
        if request.owner_rejection_kind == "domain" and (
            predecessor_material_plan_hash is None
            or predecessor_material_plan_hash == material_plan_hash(result.final_plan)
        ):
            raise RecoverablePlanSkillCandidateError(
                "owner_feedback_revision_not_material"
            )
    elif request.owner_feedback:
        raise PlanSkillContractError("owner_feedback_without_rejection")

    review = review_record(
        result,
        draft_hash=draft_hash,
        final_plan_hash=final_hash,
    )
    try:
        review_hash = validate_plan_review(
            review,
            reviewed_draft_hash=draft_hash,
            final_plan_hash=final_hash,
        )
    except PlanSkillContractError as error:
        raise RecoverablePlanSkillCandidateError(
            str(error),
            detail_path=error.detail_path,
            diagnostic=error.diagnostic,
            issues=error.issues,
        ) from error
    return draft_hash, final_hash, review_hash


def review_record(
    result: PlanSkillResult,
    *,
    draft_hash: str,
    final_plan_hash: str,
) -> dict[str, object]:
    return {
        "schema_ref": PLAN_REVIEW_SCHEMA_REF,
        "reviewed_draft_hash": draft_hash,
        "final_plan_hash": final_plan_hash,
    }


def _validate_request(
    request: PlanSkillRequest,
) -> tuple[dict[str, dict[str, object]], int]:
    if request.submission_revision < 1:
        raise PlanSkillContractError("submission_revision_invalid")
    if canonical_hash(request.context_pack) != request.context_pack_hash:
        raise PlanSkillContractError("context_pack_hash_mismatch")
    for label, value in (
        ("stage_request_ref", request.stage_request_ref),
        ("cycle_ref", request.cycle_ref),
        ("question_ref", request.question_ref),
        ("idea_set_ref", request.idea_set_ref),
        ("context_pack_ref", request.context_pack_ref),
        ("root_session_ref", request.root_session_ref),
    ):
        _require_text(value, label)

    question_binding = request.context_pack.get("accepted_question_binding")
    idea_binding = request.context_pack.get("accepted_idea_set_binding")
    if not isinstance(question_binding, dict) or not isinstance(idea_binding, dict):
        raise PlanSkillContractError("plan_context_pack_invalid")
    if (
        question_binding.get("question_ref") != request.question_ref
        or idea_binding.get("outcome_ref") != request.idea_set_ref
        or idea_binding.get("idea_set") != request.accepted_idea_set
    ):
        raise PlanSkillContractError("plan_request_binding_mismatch")
    evidence_by_ref = validate_plan_context_pack(
        request.context_pack,
        cycle_ref=request.cycle_ref,
        accepted_question_binding=cast(dict[str, object], question_binding),
    )
    revision = request.context_pack.get("evidence_reference_revision")
    if not isinstance(revision, int) or isinstance(revision, bool):
        raise PlanSkillContractError("plan_evidence_catalog_invalid")
    return evidence_by_ref, revision


def _validate_result_identity(
    request: PlanSkillRequest,
    *,
    primary_session_ref: str,
    reviewer_agent_ref: str | None,
    adapter_kind: str,
) -> None:
    for label, value in (
        ("primary_session_ref", primary_session_ref),
        ("adapter_kind", adapter_kind),
    ):
        _require_text(value, label)
    if primary_session_ref == request.root_session_ref:
        raise PlanSkillContractError("native_session_not_provider_owned")
    if request.native_session_ref is not None and (
        primary_session_ref != request.native_session_ref
    ):
        raise PlanSkillContractError("root_native_session_changed")
    if reviewer_agent_ref is not None:
        _require_text(reviewer_agent_ref, "reviewer_agent_ref")


def _validate_document(
    request: PlanSkillRequest,
    document: dict[str, object],
    *,
    evidence_by_ref: dict[str, dict[str, object]],
    evidence_revision: int,
) -> str:
    return validate_plan_document(
        document,
        question_ref=request.question_ref,
        idea_set_ref=request.idea_set_ref,
        context_pack_ref=request.context_pack_ref,
        context_pack_hash=request.context_pack_hash,
        accepted_idea_set=request.accepted_idea_set,
        evidence_by_ref=evidence_by_ref,
        evidence_reference_revision=evidence_revision,
    )


def _require_text(value: object, label: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise PlanSkillContractError(f"{label}_invalid")


def _plan_owner_rejection_prompt(request: PlanSkillRequest) -> str:
    if not request.owner_feedback:
        return ""
    revision_requirement = (
        "请逐条审视并响应以下 Owner feedback，"
        if request.owner_rejection_kind == "domain"
        else "必须修正被指出的 structured completion 问题，"
    )
    return (
        "\n这是 Owner rejection 后在同一根 Session 中的修订。"
        f"{revision_requirement}并逐条处理正式 feedback。\n"
        f"owner_rejection_kind={request.owner_rejection_kind}\n"
        f"predecessor_submission_ref={request.predecessor_submission_ref}\n"
        f"owner_rejection_receipt_ref={request.owner_rejection_receipt_ref}\n"
        f"owner_feedback={canonical_json(list(request.owner_feedback))}\n"
    )


class CodexPlanSkillAdapter(CodexIdeaSkillAdapter):
    _root_agent_kind = "plan"
    """Production Plan adapter over the shared Codex transport and supervisor."""

    def _transport_contract_failure_code(self, operation_name: str) -> str:
        if operation_name == "primary":
            return "plan_primary_result_contract_invalid"
        raise PlanSkillUnavailable("codex_operation_spool_invalid")

    def __init__(
        self,
        workspace: Path,
        *,
        executable: str = "codex",
        model_ref: str = CODEX_MODEL_REF,
        timeout_seconds: float | None = None,
        process_runner: Callable[
            [list[str], str, float | None], subprocess.CompletedProcess[str]
        ]
        | None = None,
    ) -> None:
        super().__init__(
            workspace,
            executable=executable,
            model_ref=model_ref,
            timeout_seconds=timeout_seconds,
            process_runner=process_runner,
        )

    @resource_preparation
    def runtime_binding(self) -> PlanRuntimeBinding:
        resources = _plan_skill_resources()
        resident_mcp_facts = self._resident_mcp_runtime_facts()
        harness_ref, harness_artifacts = _codex_harness_manifest(self._executable)
        adapter_source_hash = _file_sha256(Path(__file__).resolve())
        shared_adapter_source_hash = _shared_codex_adapter_source_hash()
        resident_mcp_source_hash = _file_sha256(
            Path(__file__).with_name("root_resident_mcp.py").resolve()
        )
        supervisor_source_hash = _file_sha256(
            Path(__file__).with_name("provider_supervisor.py").resolve()
        )
        _key_path, transport_key = self._transport_key()
        output_contracts = {
            "plan-envelope-template": _plan_envelope_schema(_schema_template_request()),
        }
        output_contracts = {
            name: _compile_codex_output_schema(schema)
            for name, schema in output_contracts.items()
        }
        return PlanRuntimeBinding(
            packaged_skill_bundle_hash=canonical_hash(resources),
            instruction_set_hash=canonical_hash(
                {
                    "skill_instructions": _plan_skill_instructions(
                        binding_identity_root=BINDING_SKILLS_ROOT),
                    "adapter_source_hash": adapter_source_hash,
                    "shared_adapter_source_hash": shared_adapter_source_hash,
                    "resident_mcp_source_hash": resident_mcp_source_hash,
                    "supervisor_source_hash": supervisor_source_hash,
                }
            ),
            model_ref=self._model_ref,
            harness_adapter_ref=harness_ref,
            mcp_bindings=resident_mcp_facts.mcp_bindings,
            capability_bindings=merge_root_capability_bindings(
                (
                    "approval-policy-never",
                    "filesystem-danger-full-access",
                    "user-config-loaded",
                    *(
                        ("mcp-config-empty",)
                        if not resident_mcp_facts.mcp_bindings
                        else resident_mcp_facts.capability_bindings
                    ),
                    "native-session-resume",
                    "structured-output-json-schema",
                    "trusted-local-quest-authorization",
                ),
                self._root_agent_kind, self._model_ref,
            ),
            resource_bindings=tuple(
                f"package:meta_research.skills{'' if name in SHARED_REFERENCE_PATHS else '.plan_stage'}/{name}@sha256:"
                f"{canonical_hash(content)}"
                for name, content in resources.items()
            )
            + tuple(
                f"output-schema:{name}@sha256:{canonical_hash(schema)}"
                for name, schema in output_contracts.items()
            )
            + harness_artifacts
            + (
                "adapter-source:meta_research.plan_skill@sha256:"
                f"{adapter_source_hash}",
                "adapter-source:meta_research.idea_skill@sha256:"
                f"{shared_adapter_source_hash}",
                "adapter-source:meta_research.root_resident_mcp@sha256:"
                f"{resident_mcp_source_hash}",
                "adapter-source:meta_research.provider_supervisor@sha256:"
                f"{supervisor_source_hash}",
                "disabled-codex-features:" + ",".join(_DISABLED_CODEX_FEATURES),
                "codex-config:approval_policy=never",
                "codex-config:features.multi_agent=true",
                CODEX_REASONING_EFFORT_BINDING,
                "codex-config:web_search=live",
                "output-route:codex-output-last-message/json-schema/v1",
                "provider-output-limits:"
                f"stream={PROVIDER_STREAM_MAX_BYTES};"
                f"result={PROVIDER_RESULT_MAX_BYTES}",
                self._provider_wall_clock_binding(),
                "runtime-policy:trusted-local-broad/v1",
                "sandbox-policy:danger-full-access",
                "transport-seal-key:sha256:" + transport_key_hash(transport_key),
            )
            + resident_mcp_facts.resource_bindings,
        )

    @resource_preparation
    def generate_draft(self, request: PlanSkillRequest) -> PlanSkillDraft:
        if not plan_bindings_compatible(request.runtime_binding, self.runtime_binding()):
            raise PlanSkillUnavailable("plan_runtime_binding_drift")
        lineage = _plan_owner_rejection_prompt(request)
        provider_correction = stage_provider_correction_prompt(request.provider_feedback)
        goal_guidance = (
            "当前 Quest Goal 是本请求冻结的有效版本，可被新证据质疑；"
            "不得静默改写，正式变化只能通过 research_graph.quest_goal.evolve。"
            if request.context_pack.get("quest_goal_revision") is not None
            else "当前 Plan context 未携带 Quest Goal revision。"
        )
        primary_prompt = (
            stage_position_prompt(request, "plan") + stage_replacement_prompt(request) + STAGE_CONTEXT_DELIVERY_GUIDANCE +
            "你是 Plan 主 Agent。时间预算仅作范围取舍的软估计（Appetite），不得机械截断高价值研究；"
            "优先采用成熟框架与开源基线，并仅在确需新实验/数据/综述等重工作量时拆分 work_briefs（无新工作时返回 work_briefs=[]）。"
            "Discovery pages are bounded indexes, not an exhaustive history. Read exact sources before citing them. "
            "Use research_graph.* / research_memory.* / human_interaction.read to discover and read sources. "
            "Cite verified Quest-scoped references (target_commit_*, variant_run_*, evaluation_attempt_*, metric_result_*, "
            "baseline_*, dataset_*, environment_*, asset_version_*, literature_snapshot_*, paper_id, M1/M2..., "
            "human_response_*, soft_constraint_*, goal_rev_*, reasoning_outcome_*) directly in "
            "obligations[].evidence_uses[].evidence_ref. "
            "status='covered' requires at least one evidence_use and gap_reason=null; "
            "status='gap' allows evidence_uses=[] and requires non-empty gap_reason. "
            "只在最终答复中返回单层 3 块 JSON 对象：{rationale, obligations, work_briefs}。"
            "不得创建 FormalPlan identity、Owner receipt、StageCommit、Bundle Run、Target、DAG、"
            "Worker 或 Provider；不要回传任何 64 位哈希。\n"
            "AcceptedQuestionBinding 和完整 IdeaSet 都是冻结输入。\n"
            f"{lineage}{provider_correction}\n"
            f"stage_request_ref={request.stage_request_ref}\n"
            f"cycle_ref={request.cycle_ref}\n"
            f"question_ref={request.question_ref}\n"
            f"idea_set_ref={request.idea_set_ref}\n"
            f"context_pack_ref={request.context_pack_ref}\n"
            + goal_guidance + "\n"
            f"accepted_question={canonical_json(request.accepted_question_content)}\n"
            f"完整 IdeaSet={canonical_json(request.accepted_idea_set)}\n"
            f"provider_context_view={stage_context_json('plan', request.context_pack, context_pack_ref=request.context_pack_ref, context_pack_hash=request.context_pack_hash, rg_overview=request.rg_overview)}"
        ) if request.native_session_ref is None else (
            stage_position_prompt(request, "plan") +
            "继续当前原生会话的 Plan 工作。处理本次反馈，交回完整候选。\n"
            f"{lineage}{provider_correction}"
            f"stage_request_ref={request.stage_request_ref}\n"
            f"context_pack_ref={request.context_pack_ref}\n"
            "如缺少完成本次修正所需的材料，沿此冻结引用定向补读。\n"
        )
        schema = _plan_envelope_schema(request)
        recovered = self._recover_replaced_primary(request, schema)
        original_invocation = None
        if recovered is None:
            primary_output, primary_session, _primary_stdout = self._invoke_root_operation(
                operation_name="primary",
                prompt=primary_prompt,
                schema=schema,
                native_session_ref=request.native_session_ref,
                job_ref=request.job_ref,
                run_ref=request.run_ref,
                attempt_ref=request.attempt_ref,
                root_session_ref=request.root_session_ref,
                fence_ref=request.fence_ref,
                runtime_binding=request.runtime_binding.as_dict(),
                operation_input=stage_operation_input(request, "plan"),
            )
        else:
            primary_output, primary_session, original_invocation = recovered
        if primary_session is None:
            raise PlanSkillUnavailable("codex_primary_session_missing")
        # Collaboration trace is advisory provenance.  Acceptance is based on
        # the sealed PlanDocument and the Skill-defined domain validator.
        if (
            not isinstance(primary_output, dict)
            or _CODEX_TRANSPORT_DECODE_FAILURE_KEY in primary_output
            or set(primary_output) != {"rationale", "obligations", "work_briefs"}
        ):
            is_decode_failure = (
                isinstance(primary_output, dict)
                and _CODEX_TRANSPORT_DECODE_FAILURE_KEY in primary_output
            )
            raise self._sealed_result_failure(
                job_ref=request.job_ref,
                operation_name="primary",
                native_session_ref=primary_session,
                failure_code="plan_primary_result_contract_invalid",
                detail_code="codex_plan_invalid",
                detail_path=None if is_decode_failure else "$",
                diagnostic=(
                    None
                    if is_decode_failure
                    else "Result must be a flat 3-block JSON object with exact keys {rationale, obligations, work_briefs}."
                ),
                rejected_candidate=primary_output,
            )
        try:
            derived_draft = _normalize_plan_document(
                cast(dict[str, object], primary_output), request
            )
        except PlanSkillContractError as error:
            raise self._sealed_result_failure(
                job_ref=request.job_ref,
                operation_name="primary",
                native_session_ref=primary_session,
                failure_code="plan_primary_result_contract_invalid",
                detail_code=str(error),
                rejected_candidate=primary_output,
                diagnostic=error.diagnostic,
            ) from error
        return PlanSkillDraft(
            draft=derived_draft,
            primary_session_ref=primary_session,
            adapter_kind="codex_cli",
        )

    def _recover_replaced_primary(
        self, request: PlanSkillRequest, schema: dict[str, object],
    ) -> tuple[dict[str, object], str | None, dict[str, object]] | None:
        """Consume the old job's verified reply. The successor alone can record a draft."""
        return self._recover_replaced_stage_operation(
            request, stage="plan", schema=schema,
        )

    @resource_preparation
    def finalize_draft(
        self, request: PlanSkillRequest, draft: PlanSkillDraft
    ) -> PlanSkillResult:
        # Root policy organizes advisory review before returning a candidate.
        # This retained adapter seam validates/checkpoints that candidate; it
        # neither launches a review turn nor attests a review/approval event.
        if not plan_bindings_compatible(request.runtime_binding, self.runtime_binding()):
            raise PlanSkillUnavailable("plan_runtime_binding_drift")
        if request.native_session_ref != draft.primary_session_ref:
            raise PlanSkillUnavailable("codex_primary_session_changed")
        final_value = draft.draft
        # The final document and substantive review contents remain validated
        # through ``validate_plan_skill_result``.
        try:
            derived_final_plan = _normalize_plan_document(
                cast(dict[str, object], final_value), request
            )
        except PlanSkillContractError as error:
            raise self._sealed_result_failure(
                job_ref=None,
                operation_name="local",
                native_session_ref=draft.primary_session_ref,
                failure_code="plan_local_result_contract_invalid",
                detail_code=str(error),
                rejected_candidate=(
                    cast(dict[str, object], final_value)
                    if isinstance(final_value, dict)
                    else {"plan": final_value}
                ),
                diagnostic=error.diagnostic,
            ) from error
        return PlanSkillResult(
            reviewed_draft=draft.draft,
            final_plan=derived_final_plan,
            primary_session_ref=draft.primary_session_ref,
            review_mode="advisory_unobserved",
            reviewer_agent_ref=None,
            adapter_kind=draft.adapter_kind,
        )

    def execute(self, request: PlanSkillRequest) -> PlanSkillResult:
        draft = self.generate_draft(request)
        return self.finalize_draft(
            replace(request, native_session_ref=draft.primary_session_ref),
            draft,
        )


@prepared_resource
def _plan_skill_resources() -> dict[str, str]:
    package = files("meta_research.skills.plan_stage")
    resources = (
        ("SKILL.md", package / "SKILL.md"),
        ("references/contract.md", package / "references" / "contract.md"),
        (
            "references/owner-operations.md",
            package / "references" / "owner-operations.md",
        ),
    )
    try:
        prepare_cycle_role_resources()
        return {
            **shared_reference_resources(),
            **{
                name: cycle_role_skill_text("plan") if name == "SKILL.md" else resource.read_text(encoding="utf-8")
                for name, resource in resources
            },
        }
    except (OSError, UnicodeError, ModuleNotFoundError) as error:
        raise PlanSkillUnavailable("plan_skill_resource_unavailable") from error


def _plan_skill_instructions(*, binding_identity_root: str | None = None) -> str:
    return cycle_role_instructions("plan", binding_identity_root=binding_identity_root)


def _schema_template_request() -> PlanSkillRequest:
    context_pack = {
        "accepted_question_binding": {"question_ref": "__question_ref__"},
        "accepted_idea_set_binding": {"outcome_ref": "__idea_set_ref__"},
        "evidence_catalog": [],
        "evidence_reference_revision": 0,
    }
    return PlanSkillRequest(
        stage_request_ref="__stage_request_ref__",
        cycle_ref="__cycle_ref__",
        question_ref="__question_ref__",
        idea_set_ref="__idea_set_ref__",
        context_pack_ref="__context_pack_ref__",
        context_pack_hash="__context_pack_hash__",
        context_pack=context_pack,
        accepted_question_content={},
        accepted_idea_set={"candidates": [{"key": "__idea_ref__"}]},
        root_session_ref="__root_session_ref__",
        submission_revision=1,
        runtime_binding=PlanRuntimeBinding(
            packaged_skill_bundle_hash="0" * 64,
            instruction_set_hash="0" * 64,
            model_ref="__model_ref__",
            harness_adapter_ref="__harness_adapter_ref__",
            mcp_bindings=(),
            capability_bindings=(),
            resource_bindings=(),
        ),
    )


def _plan_envelope_schema(request: PlanSkillRequest | None = None) -> dict[str, object]:
    return _plan_document_schema(request)


def _plan_document_schema(request: PlanSkillRequest | None = None) -> dict[str, object]:
    del request
    text = {"type": "string", "minLength": 1, "maxLength": PLAN_TEXT_MAX_CHARS}
    evidence_use = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "evidence_ref": text,
            "claim": text,
        },
        "required": ["evidence_ref", "claim"],
    }
    obligation = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "key": text,
            "statement": text,
            "minimum_support": text,
            "status": {"type": "string", "enum": ["covered", "gap"]},
            "evidence_uses": {"type": "array", "items": evidence_use},
            "gap_reason": {"anyOf": [{"type": "null"}, text]},
        },
        "required": ["key", "statement", "minimum_support", "status", "evidence_uses", "gap_reason"],
    }
    work_brief = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "key": text,
            "obligation_keys": {
                "type": "array",
                "minItems": 1,
                "uniqueItems": True,
                "items": text,
            },
            "goal": text,
            "design_and_constraints": text,
            "idea_refs": {
                "type": "array",
                "uniqueItems": True,
                "items": text,
            },
        },
        "required": ["key", "obligation_keys", "goal", "design_and_constraints", "idea_refs"],
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "rationale": text,
            "obligations": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_PLAN_OBLIGATIONS,
                "items": obligation,
            },
            "work_briefs": {
                "type": "array",
                "maxItems": MAX_PLAN_WORK_BRIEFS,
                "items": work_brief,
            },
        },
        "required": ["rationale", "obligations", "work_briefs"],
    }


def _normalize_plan_document(
    plan: dict[str, object], request: PlanSkillRequest | None = None,
) -> dict[str, object]:
    normalized = dict(plan)
    if request is not None:
        normalized["schema_ref"] = PLAN_DOCUMENT_SCHEMA_REF
        normalized["kind"] = "PlanDocument"
        normalized["question_ref"] = request.question_ref
        normalized["idea_set_ref"] = request.idea_set_ref
        normalized["context_pack_ref"] = request.context_pack_ref
    obligations = normalized.get("obligations")
    if isinstance(obligations, list):
        normalized["gap_set"] = [
            item["key"]
            for item in obligations
            if isinstance(item, dict) and item.get("status") == "gap" and isinstance(item.get("key"), str)
        ]
    briefs = normalized.get("work_briefs")
    if isinstance(briefs, list):
        normalized["bundle_disposition"] = "work_required" if briefs else "no_new_work_required"
    normalized.setdefault("selected_evidence_bindings", [])
    return normalized


_with_derived_answer_contract_hash = _normalize_plan_document


def _candidate_refs(idea_set: dict[str, object]) -> list[str]:
    candidates = idea_set.get("candidates")
    if not isinstance(candidates, list):
        return []
    return [
        cast(str, candidate["key"])
        for candidate in candidates
        if isinstance(candidate, dict)
        and isinstance(candidate.get("key"), str)
        and candidate["key"]
    ]
