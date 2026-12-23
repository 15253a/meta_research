"""Reconcile completed rolling Bundle work before changing its input cut."""
from dataclasses import replace
import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from meta_research.bundle_skill import (
        BundleDispatchRequest, BundleDispatchResult,
        BundleTargetBatchRequest, BundleTargetBatchResult,
        CodexBundleSkillAdapter,
    )

from meta_research.idea_skill import (
    _CODEX_TRANSPORT_DECODE_DIAGNOSTIC_KEY,
    _CODEX_TRANSPORT_DECODE_FAILURE_KEY,
    _CODEX_TRANSPORT_DECODE_PATH_KEY,
    _compile_codex_output_schema,
    _decode_codex_provider_output,
    _unwrap_codex_root_output,
)
from meta_research.sealed_provider_operations import (
    ProviderOperationUnavailable,
    operation_transport_limits as _operation_transport_limits,
    read_completed_operation as _read_completed_operation,
    read_invocation as _read_operation_invocation,
    read_sealed_invocation as _read_sealed_operation_invocation,
    read_spool_text as _read_spool_text,
    verify_operation_inputs as _verified_operation_inputs,
)
from meta_research.owners.common import canonical_hash, canonical_json
from meta_research.root_capabilities import root_capability_profile


def _completed_operation(adapter, request, operation_name, raw_schema):
    """Verify the original immutable inputs and reconcile only that operation.

    Unknown/running operations remain pending.  No call here starts a provider,
    ignores its seal, rewrites its input, or accepts output against a new cut.
    """
    directory = (adapter._workspace / "provider-operations"
                 / canonical_hash({"job_ref": request.job_ref}) / operation_name)
    _key_path, key = adapter._transport_key()
    invocation = _read_sealed_operation_invocation(directory / "invocation.json", key=key)
    expected = {k: v for k, v in invocation.items() if k != "transport_mode"}
    profile = root_capability_profile(adapter._root_agent_kind, invocation["model_ref"])
    expected.update(
        job_ref=request.job_ref, operation_name=operation_name,
        native_session_ref=request.native_session_ref, model_ref=invocation["model_ref"],
        root_capability_profile=profile.as_dict(),
        root_capability_profile_hash=profile.digest,
        output_schema_hash=canonical_hash(_compile_codex_output_schema(raw_schema)),
    )
    if not getattr(request, "replayable_continuation_attempts", ()):
        expected["mcp_url"] = adapter._root_resident_mcp.endpoint_url
    invocation = _read_operation_invocation(
        directory / "invocation.json", key=key, expected_base=expected,
    )
    invocation_hash = canonical_hash(invocation)
    _verified_operation_inputs(directory, invocation_hash=invocation_hash)
    limits = _operation_transport_limits(invocation)
    encoded_input = _read_spool_text(directory / "business-input.json", limits.prompt_max_bytes)
    operation_input = json.loads(encoded_input)
    if (not isinstance(operation_input, dict)
            or canonical_json(operation_input) != encoded_input
            or canonical_hash(operation_input) != invocation.get("operation_input_hash")):
        raise ProviderOperationUnavailable("codex_operation_spool_invalid")
    output, session, _stdout = _read_completed_operation(
        directory, invocation_hash=invocation_hash,
        native_session_ref=request.native_session_ref, transport_limits=limits,
    )
    try:
        output = _decode_codex_provider_output(
            _unwrap_codex_root_output(output, raw_schema), raw_schema,
        )
    except ProviderOperationUnavailable as error:
        if error.code != "codex_json_object_transport_invalid":
            raise
        decode_error: dict[str, object] = {
            _CODEX_TRANSPORT_DECODE_FAILURE_KEY: error.code,
        }
        detail_path = getattr(error, "detail_path", None)
        if isinstance(detail_path, str) and detail_path.strip():
            decode_error[_CODEX_TRANSPORT_DECODE_PATH_KEY] = detail_path.strip()
        diagnostic = getattr(error, "diagnostic", None)
        if not (isinstance(diagnostic, str) and diagnostic.strip()):
            feedback = getattr(error, "rejected_feedback", ())
            if isinstance(feedback, (tuple, list)):
                joined = "; ".join(
                    item.strip()
                    for item in feedback
                    if isinstance(item, str) and item.strip()
                )
                if joined:
                    diagnostic = joined
        if isinstance(diagnostic, str) and diagnostic.strip():
            decode_error[_CODEX_TRANSPORT_DECODE_DIAGNOSTIC_KEY] = diagnostic.strip()
        output = decode_error
    return operation_input, output, session


def _correction(
    adapter,
    request,
    operation_name,
    detail,
    verified_native_session_ref,
    *,
    detail_path: str | None = None,
    diagnostic: str | None = None,
    rejected_candidate: dict[str, object] | None = None,
):
    raise adapter._sealed_result_failure(
        job_ref=request.job_ref, operation_name=operation_name,
        native_session_ref=verified_native_session_ref,
        failure_code="bundle_review_result_contract_invalid", detail_code=detail,
        detail_path=detail_path, diagnostic=diagnostic,
        rejected_candidate=rejected_candidate,
    )


def _matching_rolling_predecessor(request, operation_input):
    from meta_research.bundle_skill import _rolling_operation_identity

    identity = operation_input.get("identity")
    if identity != _rolling_operation_identity(request):
        raise ProviderOperationUnavailable("codex_operation_identity_conflict")
    fields = operation_input.get("request")
    if not isinstance(fields, dict):
        raise ProviderOperationUnavailable("codex_operation_identity_conflict")
    if "attempt_ref" in fields and "fence_ref" in fields:
        recorded_attempt = fields.get("attempt_ref")
        recorded_fence = fields.get("fence_ref")
    else:
        cp = fields.get("inbox_checkpoint")
        if not isinstance(cp, dict):
            raise ProviderOperationUnavailable("codex_operation_identity_conflict")
        recorded_attempt = cp.get("attempt_ref")
        recorded_fence = cp.get("fence_ref")
    if (recorded_attempt, recorded_fence) == (request.attempt_ref, request.fence_ref):
        return request, False
    for old_attempt, old_fence, _generation in getattr(
        request, "replayable_continuation_attempts", ()
    ):
        if (recorded_attempt, recorded_fence) == (old_attempt, old_fence):
            return replace(request, attempt_ref=old_attempt, fence_ref=old_fence), True
    raise ProviderOperationUnavailable("codex_operation_identity_conflict")


def _inbox_checkpoint_equivalent(
    original_cp: object,
    current_cp: object,
    *,
    replayed_from_retired: bool,
    replayable_checkpoints: tuple[dict[str, object], ...],
    expected_run_ref: str,
    expected_attempt_ref: str,
    expected_fence_ref: str,
) -> bool:
    if original_cp == current_cp:
        return True
    if not replayed_from_retired:
        return False
    if (
        not isinstance(original_cp, dict)
        or not isinstance(current_cp, dict)
        or original_cp not in replayable_checkpoints
    ):
        return False
    return (
        original_cp.get("run_ref") == expected_run_ref
        and original_cp.get("attempt_ref") == expected_attempt_ref
        and original_cp.get("fence_ref") == expected_fence_ref
        and original_cp.get("cursor") == current_cp.get("cursor")
        and original_cp.get("generation") == current_cp.get("generation")
    )


def recover_rejected_dispatch(
    adapter: "CodexBundleSkillAdapter", request: "BundleDispatchRequest", operation_name: str,
) -> "BundleDispatchResult | None":
    """Preserve a completed result; superseded inputs require a new Attempt."""
    from meta_research.bundle_skill import (
        BundleSkillContractError, _bundle_dispatch_result_from_output, _dispatch_schema,
        _error_detail_fields, _extract_transport_decode_failure,
        validate_bundle_dispatch_result,
    )
    if request.job_ref is None:
        return None
    try:
        operation_input, output, session = _completed_operation(
            adapter, request, operation_name, _dispatch_schema(),
        )
        if operation_input.get("kind") != "bundle_dispatch":
            raise ProviderOperationUnavailable("codex_operation_identity_conflict")
        matched_request, replayed_from_retired = _matching_rolling_predecessor(
            request, operation_input
        )
        fields = operation_input["request"]
        if not isinstance(fields, dict):
            raise ValueError("invalid dispatch input")
        if fields.get("generation") != request.generation:
            raise ProviderOperationUnavailable("codex_operation_identity_conflict")
        if not isinstance(fields["frontier"], list) or not isinstance(fields["state"], dict):
            raise ValueError("invalid dispatch input")
        original = replace(
            matched_request, frontier=tuple(fields["frontier"]), state=fields["state"],
            inbox_checkpoint=fields["inbox_checkpoint"],
            quest_goal_revision=fields.get("quest_goal_revision"),
        )
    except ProviderOperationUnavailable:
        raise
    except (OSError, UnicodeDecodeError, ValueError, KeyError, TypeError) as error:
        raise ProviderOperationUnavailable("codex_operation_spool_invalid") from error
    try:
        result = _bundle_dispatch_result_from_output(output, session)
        validate_bundle_dispatch_result(original, result)
    except BundleSkillContractError as error:
        detail_code, detail_path, diagnostic = _error_detail_fields(error)
        decode_failure = _extract_transport_decode_failure(output)
        if decode_failure is not None:
            if detail_path is None:
                detail_path = decode_failure[1]
            if diagnostic is None:
                diagnostic = decode_failure[2]
        _correction(
            adapter,
            request,
            operation_name,
            detail_code,
            session,
            detail_path=detail_path,
            diagnostic=diagnostic,
            rejected_candidate=None,
        )
    inbox_equivalent = _inbox_checkpoint_equivalent(
        original.inbox_checkpoint,
        request.inbox_checkpoint,
        replayed_from_retired=replayed_from_retired,
        replayable_checkpoints=request.replayable_inbox_checkpoints,
        expected_run_ref=matched_request.run_ref,
        expected_attempt_ref=matched_request.attempt_ref,
        expected_fence_ref=matched_request.fence_ref,
    )
    if (original.frontier != request.frontier or original.state != request.state
            or not inbox_equivalent
            or original.quest_goal_revision != request.quest_goal_revision):
        _correction(adapter, request, operation_name, "bundle_operation_inputs_changed", session)
    return result if replayed_from_retired else None


def recover_rejected_target_batch(
    adapter: "CodexBundleSkillAdapter", request: "BundleTargetBatchRequest", operation_name: str,
) -> "BundleTargetBatchResult | None":
    """Use the original batch closure for validation before Owner correction."""
    from meta_research.bundle_output_assembly import assemble_strategy_update
    from meta_research.bundle_skill import (
        BundleSkillContractError, BundleTargetBatchResult, _error_detail_fields,
        _extract_transport_decode_failure, _target_batch_schema,
        validate_bundle_target_batch_result,
    )
    from meta_research.bundle_target_contract import BundleTargetContractError
    if request.job_ref is None:
        return None
    try:
        operation_input, output, session = _completed_operation(
            adapter, request, operation_name, _target_batch_schema(request),
        )
        if operation_input.get("kind") != "bundle_target_batch":
            raise ProviderOperationUnavailable("codex_operation_identity_conflict")
        matched_request, replayed_from_retired = _matching_rolling_predecessor(
            request, operation_input
        )
        context = operation_input["request"]
        identity_names = (
            "stage_request_ref", "run_ref", "attempt_ref", "fence_ref", "root_session_ref",
            "graph_ref", "formal_plan_ref", "context_pack_ref", "context_pack_hash",
            "base_generation", "base_head_receipt",
        )
        if (not isinstance(context, dict)
                or any(context.get(name) != getattr(matched_request, name) for name in identity_names)
                or context.get("runtime_binding_hash") != canonical_hash(matched_request.runtime_binding.as_dict())
                or context.get("initial_target_plan_hash") != canonical_hash(matched_request.initial_target_plan)
                or context.get("formal_plan") != matched_request.plan_document):
            raise ProviderOperationUnavailable("codex_operation_identity_conflict")
        if not isinstance(context.get("current_targets"), list) or not isinstance(context.get("target_commits"), list):
            raise ValueError("invalid batch closure")
        original = replace(
            matched_request, current_targets=tuple(context["current_targets"]),
            target_commits=tuple(context["target_commits"]),
            inbox_checkpoint=context["inbox_checkpoint"],
            quest_goal_revision=context.get("quest_goal_revision"),
        )
    except ProviderOperationUnavailable:
        raise
    except (OSError, UnicodeDecodeError, ValueError, KeyError, TypeError) as error:
        raise ProviderOperationUnavailable("codex_operation_spool_invalid") from error
    decode_failure = _extract_transport_decode_failure(output)
    if decode_failure is not None:
        _correction(
            adapter,
            request,
            operation_name,
            "codex_bundle_target_batch_invalid",
            session,
            detail_path=decode_failure[1],
            diagnostic=decode_failure[2],
            rejected_candidate=None,
        )
    from meta_research.bundle_output_assembly import (
        assemble_bundle_target_spec_8_to_candidate,
        assemble_target_batch_strategy_update,
    )

    strategy_update = output.get("strategy_update")
    action = output.get("action", "propose_targets")
    replan_basis = output.get("replan_basis")
    rationale = output.get("rationale") or output.get("notes")
    try:
        if action == "propose_targets" and strategy_update is None and isinstance(output.get("targets"), list):
            mapped_candidates = [
                assemble_bundle_target_spec_8_to_candidate(item, original.plan_document)
                for item in output["targets"]
            ]
            strategy_update = {
                "notes": str(output.get("notes") or rationale or ""),
                "candidates": mapped_candidates,
                "requires_accepted_labels": [],
                "strategy_complete": False,
            }
        validated_briefs: list[dict[str, str]] | None = None
        raw_escalation = output.get("escalation") if action == "close_bundle" else None
        if action == "close_bundle" and strategy_update is None:
            from meta_research.bundle_protocol import BundleProtocolError, validate_brief_reports
            from meta_research.bundle_skill import _effective_executed_brief_keys

            raw_briefs = output.get("brief_reports") or []
            plan_brief_keys = [
                str(b["key"])
                for b in (original.plan_document.get("work_briefs") or ())
                if isinstance(b, dict) and isinstance(b.get("key"), str)
            ]
            executed_keys = (
                set(request.executed_brief_keys)
                if original.executed_brief_keys is None and request.executed_brief_keys is not None
                else _effective_executed_brief_keys(original)
            )
            try:
                validated_briefs = validate_brief_reports(
                    plan_brief_keys=plan_brief_keys,
                    brief_reports=raw_briefs,
                    executed_brief_keys=executed_keys,
                )
            except BundleProtocolError as error:
                _correction(
                    adapter,
                    request,
                    operation_name,
                    "bundle_close_brief_reports_invalid",
                    session,
                    detail_path="brief_reports",
                    diagnostic=str(error),
                    rejected_candidate=output,
                )
        if action in {"propose_targets", "close_bundle", "complete_bundle"} and (
            action in {"close_bundle", "complete_bundle"} or isinstance(strategy_update, dict)
        ):
            strategy_update = assemble_target_batch_strategy_update(
                action,
                strategy_update,
                rationale,
                original.plan_document,
                revision=original.base_generation + 2,
                replan_basis=replan_basis,
                brief_reports=validated_briefs,
                escalation=raw_escalation,
            )
    except BundleTargetContractError as error:
        _correction(
            adapter,
            request,
            operation_name,
            error.code,
            session,
            detail_path=error.detail_path,
            diagnostic=error.diagnostic,
            rejected_candidate=output,
        )
    result = BundleTargetBatchResult(
        strategy_update=strategy_update, rationale=rationale,
        native_session_ref=session, adapter_kind="codex_cli",
        action=action, replan_basis=replan_basis,
    )
    try:
        validate_bundle_target_batch_result(original, result)
    except BundleSkillContractError as error:
        detail_code, detail_path, diagnostic = _error_detail_fields(error)
        _correction(
            adapter,
            request,
            operation_name,
            detail_code,
            session,
            detail_path=detail_path,
            diagnostic=diagnostic,
        )
    inbox_equivalent = _inbox_checkpoint_equivalent(
        original.inbox_checkpoint,
        request.inbox_checkpoint,
        replayed_from_retired=replayed_from_retired,
        replayable_checkpoints=request.replayable_inbox_checkpoints,
        expected_run_ref=matched_request.run_ref,
        expected_attempt_ref=matched_request.attempt_ref,
        expected_fence_ref=matched_request.fence_ref,
    )
    if (original.current_targets != request.current_targets
            or original.target_commits != request.target_commits
            or not inbox_equivalent
            or original.quest_goal_revision != request.quest_goal_revision):
        _correction(adapter, request, operation_name, "bundle_operation_inputs_changed", session)
    return result if replayed_from_retired else None
