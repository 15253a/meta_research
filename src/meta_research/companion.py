from __future__ import annotations

import json
import logging
import os
import secrets
import subprocess
import threading
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Literal, Protocol

from meta_research.chat_progress import (
    CHAT_REPLY_PROGRESS_INSTRUCTION,
    preserve_existing_reply_prompt,
    read_chat_reply,
)
from meta_research.codex_runtime import CODEX_MODEL_REF
from meta_research.idea_skill import (
    CodexIdeaSkillAdapter,
    IdeaSkillUnavailable,
    _read_operation_invocation,
    _file_sha256,
)
from meta_research.owners.common import (
    OwnerConflict,
    canonical_hash,
    deterministic_short_ref,
)
from meta_research.system_prompt import read_output_language
from meta_research.provider_supervisor import (
    ProviderSupervisorError,
    read_transport_key_for_operation,
)
from meta_research.quest_drafting import (
    INTENT_REPLY_MAX_LENGTH,
    QUESTION_CONTENT_GUIDANCE,
    DraftingUnavailable,
    IntentDraftingProvider,
    IntentTurnRequest,
    IntentTurnResult,
    ProposalDrafter,
    _canonical_json,
    _proposal_schema,
    _reply_schema,
    _validated_agent_proposal,
    _validated_question,
)
from meta_research.root_capabilities import RootCapabilityProfile, root_capability_profile
from meta_research.resource_preparation import resource_preparation
from meta_research.creation_basis import (
    CreationValidationError,
    InitializationUnderstandingRequest, InitializationUnderstandingResult,
    FirstQuestionSynthesisRequest, FirstQuestionSynthesisResult,
    _schema_validation_errors,
    first_creation_instructions,
    material_alias_entries, material_alias_map,
    understanding_schema, revision_schema, reassessment_schema,
    validate_reference_understanding, validate_revision_payload,
)


logger = logging.getLogger(__name__)


_CREATION_DIRECT_MCP_SHAPES: dict[str, dict[str, object]] = {
    "research_workspace.materials.discover": {
        "reference_ref": "<reference_ref>",
        "path": "",
        "limit": 50,
    },
    "research_workspace.materials.read": {
        "reference_ref": "<reference_ref>",
        "path": "<relative_path_or_empty>",
        "observation_ref": "<from_discover>",
        "offset": 0,
        "max_bytes": 65536,
    },
    "research_workspace.materials.copy": {
        "reference_ref": "<reference_ref>",
        "path": "<relative_path_or_empty>",
        "observation_ref": "<from_discover>",
        "effect_id": "<unique_effect_id>",
    },
    "effects.reconcile": {
        "operation_id": "research_workspace.materials.copy",
        "effect_id": "<unique_effect_id>",
    },
    "research_memory.creation_basis.read": {
        "basis_ref": "<basis_ref>",
        "view": "understanding",
    },
    "research_memory.content.read": {
        "source_ref": "<source_ref>",
        "version_ref": "<version_ref>",
    },
}

_CREATION_UNKNOWN_OUTCOME_CODES = frozenset({
    "protected_creation_unknown_outcome",
    "codex_operation_reconciliation_pending",
    "codex_job_outcome_unknown",
    "codex_job_spool_invalid",
    "codex_job_spool_conflict",
})


@dataclass(frozen=True)
class SideThreadInitResult:
    """Engine-agnostic initialization payload for a read-only /side thread.

    Phase 1 uses ``mode="summary_context"`` with deterministic bounded context
    from the parent writing session. Future engines with native thread-fork
    support can plug in ``mode="native_fork"`` behind ``SideThreadInitializer``
    without changing HC ledgers or HTTP contracts.
    """

    mode: Literal["summary_context", "native_fork"]
    native_session_ref: str | None
    seed_context: dict[str, object]

    def as_dict(self) -> dict[str, object]:
        return {
            "mode": self.mode,
            "native_session_ref": self.native_session_ref,
            **self.seed_context,
        }


class SideThreadInitializer(Protocol):
    def initialize(
        self,
        *,
        parent_session_ref: str,
        parent_native_session_ref: str | None,
        seed_context: dict[str, object],
    ) -> SideThreadInitResult: ...


class SummaryContextSideThreadInitializer:
    """Default engine-agnostic /side initializer (summary context, fresh thread)."""

    def initialize(
        self,
        *,
        parent_session_ref: str,
        parent_native_session_ref: str | None,
        seed_context: dict[str, object],
    ) -> SideThreadInitResult:
        del parent_native_session_ref
        return SideThreadInitResult(
            mode="summary_context",
            native_session_ref=None,
            seed_context={
                "parent_session_ref": parent_session_ref,
                **seed_context,
            },
        )


DEFAULT_SIDE_THREAD_INITIALIZER: SideThreadInitializer = SummaryContextSideThreadInitializer()


class CodexCompanionAdapter(
    CodexIdeaSkillAdapter, ProposalDrafter, IntentDraftingProvider
):
    """One persistent Companion Root serving creation, synthesis, and conversation turns.

    Companion turns resume their generation's native Root Session; `/new`
    starts a fresh generation in the same workspace. First-creation
    understanding, reassessment, synthesis, and manual-question drafting run
    directly in this persistent session under host-direct-v1.
    """

    _root_agent_kind = "companion"
    _reconciliation_operation_names = (
        "companion-turn",
        "companion-turn-replacement",
        "companion-turn-repair",
        "proposal-fork",
        "initialization-understanding",
        "first-question-synthesis",
    )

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
        self._creation_call_lock = threading.RLock()
        self._creation_calls = {}
        self._creation_stops = set()
        self._creation_outcomes = {}

    def capability_profile(self) -> RootCapabilityProfile:
        return root_capability_profile("companion")

    def close_failed_initialization_work(self, initialization_id, draft_revision, draft_hash):
        from meta_research.creation_failure_cleanup import close_failed_initialization_work
        close_failed_initialization_work(self, initialization_id, draft_revision, draft_hash)

    @resource_preparation
    def runtime_binding(self):
        binding = super().runtime_binding()
        creation = first_creation_instructions()
        guidance = (Path(__file__).parent / "skills" / "companion-work.md").read_text(encoding="utf-8")
        source_hash = _file_sha256(Path(__file__).resolve())
        handoff_hash = _file_sha256(Path(__file__).with_name("companion_native_handoff.py"))
        return replace(binding,
            packaged_skill_bundle_hash=canonical_hash({
                "inherited": binding.packaged_skill_bundle_hash, "companion-work.md": guidance,
                "first_creation": creation["bundle_hash"],
            }),
            instruction_set_hash=canonical_hash({
                "inherited": binding.instruction_set_hash,
                "companion-work.md": guidance, "companion_source": source_hash,
                "native_handoff_source": handoff_hash,
                "first_creation": creation["bundle_hash"],
            }),
            resource_bindings=(*binding.resource_bindings,
                "package:meta_research.skills/companion-work.md@sha256:" + canonical_hash(guidance),
                "package:meta_research.skills/first_creation@sha256:" + creation["bundle_hash"],
                "adapter-source:meta_research.companion@sha256:" + source_hash,
                "adapter-source:meta_research.companion_native_handoff@sha256:" + handoff_hash),
        )

    def _invoke(self, **kwargs):
        binding = kwargs.get("workspace_binding")
        native = kwargs.get("native_session_ref")
        job = kwargs.get("job_ref")
        # Existing operations keep their frozen input and terminal failure.
        # Custody is prepared only for a new formally scoped native call.
        if binding is not None and native and job and kwargs.get("invocation_runner") is None:
            invocation = (self._workspace / "provider-operations" / canonical_hash({"job_ref": job})
                          / kwargs["operation_name"] / "invocation.json")
            if not invocation.exists():
                from meta_research.companion_native_handoff import ensure_companion_native_handoff
                from meta_research.semantic_mcp import SemanticMcpError
                try:
                    ensure_companion_native_handoff(self, binding, native)
                except (OwnerConflict, SemanticMcpError) as error:
                    raise IdeaSkillUnavailable(error.code) from error
                except (OSError, ValueError, TypeError, KeyError) as error:
                    raise IdeaSkillUnavailable("companion_native_handoff_invalid") from error
        return super()._invoke(**kwargs)

    def _stop_and_reconcile_target(self, target_ref: str, *, is_durable: bool) -> bool:
        ok = True
        try:
            self._request_durable_job_stop(target_ref)
        except IdeaSkillUnavailable:
            ok = False
        cancel_result: object = None
        cancel_runner = getattr(self._runner, "cancel_job", None)
        if callable(cancel_runner):
            try:
                cancel_result = cancel_runner(target_ref)
            except IdeaSkillUnavailable:
                ok = False
        if is_durable:
            try:
                if not self._reconcile_cancelled_job_spools(target_ref):
                    ok = False
            except IdeaSkillUnavailable:
                ok = False
        else:
            operation_root = (
                self._workspace
                / "provider-operations"
                / canonical_hash({"job_ref": target_ref})
            )
            if (
                operation_root.exists()
                and cancel_result is not True
                and self.reconcile_job(target_ref) != "terminal"
            ):
                ok = False
        return ok

    def cancel_job(self, job_ref: str) -> bool:
        with self._creation_call_lock:
            active_works = [
                (key, work)
                for key, work in self._creation_calls.items()
                if key == job_ref or key.startswith(job_ref + ":")
            ]
            outcomes = [
                value
                for key, value in self._creation_outcomes.items()
                if key == job_ref or key.startswith(job_ref + ":")
            ]
            self._creation_stops.add(job_ref)
        target_refs = [job_ref]
        for key, _work in active_works:
            if key not in target_refs:
                target_refs.append(key)
        db_states: list[str] = []
        if self._workspaces is not None:
            from sqlalchemy import text
            with self._workspaces._hc._database.read() as connection:
                rows = connection.execute(text("SELECT operation_ref,state FROM hc_creation_material_operations")).all()
            for row in rows:
                if row.operation_ref == job_ref or row.operation_ref.startswith(job_ref + ":"):
                    db_states.append(row.state)
                    if row.operation_ref not in target_refs:
                        target_refs.append(row.operation_ref)
        is_durable = callable(getattr(self._runner, "run_durable_job", None))
        reconciled_all = True
        for target_ref in target_refs:
            if not self._stop_and_reconcile_target(target_ref, is_durable=is_durable):
                reconciled_all = False
        if active_works:
            works_ended = all(work.request_stop()["descendants_ended"] for _, work in active_works)
            return reconciled_all and works_ended
        if outcomes:
            return reconciled_all and all(outcome["descendants_ended"] for outcome in outcomes)
        if db_states:
            return reconciled_all and all(state in {"sealed", "failed"} for state in db_states)
        return reconciled_all

    def _extract_literature_validation_context(
        self, literature_snapshot: dict[str, object] | None
    ) -> tuple[dict[str, object], str | None]:
        ledger_papers: dict[str, object] = {}
        completion: str | None = None
        if not isinstance(literature_snapshot, dict):
            return ledger_papers, completion
        if isinstance(literature_snapshot.get("completion"), str):
            completion = str(literature_snapshot["completion"])
        ledger_body = literature_snapshot.get("papers_ledger")
        if isinstance(ledger_body, dict) and isinstance(ledger_body.get("papers"), dict):
            ledger_papers = dict(ledger_body["papers"])
        source_snap = literature_snapshot.get("source_snapshot")
        snap_ref = source_snap.get("snapshot_ref") if isinstance(source_snap, dict) else None
        if isinstance(snap_ref, str) and snap_ref and self._workspaces is not None:
            try:
                memory = self._workspaces._hc._research_memory
                metadata = memory.read_literature_snapshot_metadata(snap_ref)
                if isinstance(metadata.get("completion"), str):
                    completion = str(metadata["completion"])
                meta_ledger = metadata.get("papers_ledger")
                if isinstance(meta_ledger, dict) and isinstance(meta_ledger.get("papers"), dict):
                    ledger_papers = dict(meta_ledger["papers"])
            except Exception:
                pass
        return ledger_papers, completion

    def _build_revision_understanding_validator(self, basis: dict[str, object] | None, work):
        if (
            not isinstance(basis, dict)
            or basis.get("input_identity") is None
            or self._workspaces is None
        ):
            return None
        from meta_research.creation_inputs import CreationInputIdentity, MaterialSet, ReadWitness

        prior = CreationInputIdentity.from_dict(basis["input_identity"])
        current_consumed = work.operation.identity().consumed if work is not None else ()
        consumed = {item.witness_ref: item for item in (*prior.consumed, *current_consumed)}
        live = tuple(
            ReadWitness(**item["witness"])
            for item in basis.get("inherited_evidence", [])
            if item["kind"] == "live_source"
        )
        historical = tuple(
            ReadWitness(**item["witness"])
            for item in basis.get("inherited_evidence", [])
            if item["kind"] == "managed_history"
        )
        inherited_selection = tuple(
            item["source"]
            for item in basis.get("sources", [])
            if item.get("inherited_from") is not None
        )
        inputs = MaterialSet(prior.anchor, tuple(basis["material_references"]["references"]))
        effective = CreationInputIdentity(
            prior.anchor,
            prior.material_set_hash,
            tuple(consumed.values()) + live,
        )

        def _validate_u(candidate_u):
            return validate_reference_understanding(
                candidate_u,
                inputs,
                effective,
                self._workspaces.server_files,
                historical,
                inherited_selection,
            )

        return _validate_u

    def _build_synthesis_validator(self, request: FirstQuestionSynthesisRequest):
        def _validate(raw: dict[str, object], work) -> dict[str, object]:
            if not isinstance(raw, dict):
                raise CreationValidationError(
                    "proposal_output_invalid",
                    ["$: expected a JSON object with keys 'content' and 'revision'"],
                )
            errors: list[str] = []
            extra = sorted(set(raw) - {"content", "revision"})
            for key in extra:
                errors.append(f"{key}: unexpected property {key!r}")
            if "content" not in raw:
                errors.append("content: required property missing")
            if "revision" not in raw:
                errors.append("revision: required property missing")

            validated_content: dict[str, str] | None = None
            if "content" in raw:
                content_errors = _schema_validation_errors(
                    _proposal_schema(),
                    raw["content"],
                    prefix="content.",
                )
                if content_errors:
                    errors.extend(content_errors)
                else:
                    try:
                        validated_content = _validated_question(raw["content"])
                    except (TypeError, ValueError) as exc:
                        errors.append(f"content: {exc}")

            revision_failed = False
            normalized_revision = raw.get("revision")
            if "revision" in raw:
                if request.literature_snapshot is None:
                    if raw["revision"] is not None:
                        revision_failed = True
                        errors.append("revision: expected null on direct route")
                else:
                    ledger_papers, completion = self._extract_literature_validation_context(
                        request.literature_snapshot
                    )
                    try:
                        normalized_revision, _ = validate_revision_payload(
                            raw["revision"],
                            predecessor=request.basis,
                            ledger_papers=ledger_papers,
                            completion=completion,
                            prefix="revision.",
                            validate_understanding_fn=self._build_revision_understanding_validator(
                                request.basis, work
                            ),
                        )
                    except CreationValidationError as err:
                        revision_failed = True
                        errors.extend(err.validation_errors)

            if errors:
                code = (
                    "creation_revision_invalid"
                    if revision_failed and validated_content is not None
                    else "proposal_output_invalid"
                )
                raise CreationValidationError(code, errors)
            return {"content": validated_content, "revision": normalized_revision}

        return _validate

    def _protected_creation_invoke(
        self,
        request,
        *,
        operation_name,
        prompt,
        schema,
        native_session_ref,
        inputs,
        guidance_keys: tuple[str, ...] | None = None,
        include_direct_mcp: bool = True,
        validator: Callable[[dict[str, object], object], dict[str, object]] | None = None,
    ):
        from meta_research.runtime_conditions import render_runtime_conditions
        if self._workspaces is None or not request.job_ref:
            raise IdeaSkillUnavailable("protected_creation_runtime_unavailable")
        try:
            work = self._workspaces.protected_creation(self._creation_workspace(request), inputs, operation_ref=request.job_ref)
        except OwnerConflict as error:
            raise IdeaSkillUnavailable(error.code) from error
        basis = getattr(request, "basis", None)
        if basis is None:
            basis = getattr(request, "creation_basis", None)
        extra = ()
        if basis is not None:
            work.bind_context_readers(basis, getattr(request, "literature_snapshot", None))
            extra = ("research_memory.creation_basis.read", "research_memory.content.read")
        elif getattr(request, "reassessment", None) is not None:
            work.bind_reassessment_readers(request.reassessment)
            extra = ("research_memory.creation_basis.read", "research_memory.content.read")
        all_guidance = first_creation_instructions()["paths"]
        if guidance_keys is None:
            guidance = dict(all_guidance)
        else:
            guidance = {key: all_guidance[key] for key in guidance_keys if key in all_guidance}
        context = getattr(request, "context", None)
        context_files = {}
        if context is not None:
            original_binding = self._creation_workspace(request)
            context_files = {item["path"]: str(original_binding.directory / item["path"])
                             for item in context["manifest"]}
        extra_runtime_conditions = render_runtime_conditions(
            self._workspace, initialization_id=request.initialization_id
        )
        precancelled = False
        repair_job_ref: str | None = None
        with self._creation_call_lock:
            if request.job_ref in self._creation_calls:
                raise IdeaSkillUnavailable("protected_creation_active")
            self._creation_calls[request.job_ref] = work
            precancelled = any(
                request.job_ref == key or request.job_ref.startswith(key + ":")
                for key in self._creation_stops
            )
        final_outcome = {"status": "unknown_outcome", "descendants_ended": False}
        is_durable = callable(getattr(self._runner, "run_durable_job", None))
        try:
            if precancelled:
                raise IdeaSkillUnavailable("codex_cli_stopped")
            access = work.channel(extra) if include_direct_mcp else None
            alias_entries = material_alias_entries(inputs.references)
            if include_direct_mcp and access is not None:
                mounted_summary = [dict(entry) for entry in alias_entries]
                binding_payload: dict[str, object] = {
                    "execution": work.execution_binding,
                    "mounted_references_summary": mounted_summary,
                    "material_references": inputs.as_dict(),
                    "guidance_files": guidance,
                    "context_files": context_files,
                }
                direct_mcp = {
                    op_id: _CREATION_DIRECT_MCP_SHAPES[op_id]
                    for op_id in access.operation_ids
                    if op_id in _CREATION_DIRECT_MCP_SHAPES
                }
                binding_payload["direct_mcp_operations"] = direct_mcp
            else:
                mounted_summary = [
                    {key: value for key, value in entry.items() if key != "reference_ref"}
                    for entry in alias_entries
                ]
                binding_payload = {
                    "execution": work.execution_binding,
                    "mounted_references_summary": mounted_summary,
                    "guidance_files": guidance,
                    "context_files": context_files,
                }
            prompt += "\n\nProtected creation binding and explicit guidance file locations:\n" + _canonical_json(binding_payload)
            if include_direct_mcp:
                prompt += (
                    "\nYou run directly on the host with full shell/Python tools and granted MCP operations. "
                    "Registered mounted_references_summary / material_references are directly accessible at their host absolute_path "
                    "(read-only originals; never modify originals in place) and also through direct_mcp_operations. "
                    "Each entry in mounted_references_summary carries its short material_key alias (M1, M2, ...). "
                    "You may call any listed MCP operation directly via tools.call(operation_id=..., arguments=...) without calling "
                    "tools.catalog.page or tools.contracts.read first. "
                    "Read guidance through guidance_files (exact host paths) and sealed context through context_files "
                    "(keys preserve canonical manifest paths; values are host paths). "
                    "You may freely inspect files directly on the host (ls, head, tail, wc, grep, python, etc.); "
                    "use execution.work_directory only for scratch output if needed."
                )
            else:
                prompt += (
                    "\nYou run directly on the host with shell tools. "
                    "Mounted materials in mounted_references_summary are directly accessible at their host absolute_path "
                    "(read-only originals; never modify originals in place). "
                    "Cite them strictly by their short material_key (such as M1, M2) from mounted_references_summary. "
                    "Do only the shallow preliminary scan defined in the inlined first_creation skill."
                )
            raw, native_ref, stdout = self._invoke(
                operation_name=operation_name,
                prompt=prompt,
                schema=schema,
                native_session_ref=native_session_ref,
                job_ref=request.job_ref,
                workspace_binding=work.binding,
                invocation_runner=None,
                provider_execution_binding=work.execution_binding,
                mcp_url=None if access is None else access.url,
                mcp_token=None if access is None else access.token,
                mcp_scope_binding_hash=None if access is None else access.scope_binding_hash,
                authorized_operation_ids=() if access is None else access.operation_ids,
                extra_runtime_conditions=extra_runtime_conditions,
                include_external_mcp=include_direct_mcp,
            )
            if validator is not None:
                try:
                    raw = validator(raw, work)
                except CreationValidationError as first_error:
                    logger.warning(
                        "Creation validation failed on attempt 1 (operation=%s, job_ref=%s, code=%s): %s",
                        operation_name,
                        request.job_ref,
                        first_error.code,
                        "; ".join(first_error.validation_errors),
                    )
                    if not isinstance(native_ref, str) or not native_ref:
                        raise
                    with self._creation_call_lock:
                        repair_cancelled = any(
                            request.job_ref == key or request.job_ref.startswith(key + ":")
                            for key in self._creation_stops
                        )
                        if repair_cancelled:
                            raise IdeaSkillUnavailable("codex_cli_stopped")
                        repair_job_ref = f"{request.job_ref}:repair:1"
                        self._creation_calls[repair_job_ref] = work
                    bullet_errors = "\n".join(f"- {item}" for item in first_error.validation_errors)
                    repair_prompt = (
                        "Your previous JSON output failed minimal schema/reference validation on these exact fields:\n"
                        f"{bullet_errors}\n"
                        "Return ONLY the corrected JSON object fixing these fields (do not re-read files unless needed)."
                    )
                    raw, repaired_native_ref, stdout = self._invoke(
                        operation_name=operation_name,
                        prompt=repair_prompt,
                        schema=schema,
                        native_session_ref=native_ref,
                        job_ref=repair_job_ref,
                        workspace_binding=work.binding,
                        invocation_runner=None,
                        provider_execution_binding=work.execution_binding,
                        mcp_url=None if access is None else access.url,
                        mcp_token=None if access is None else access.token,
                        mcp_scope_binding_hash=None if access is None else access.scope_binding_hash,
                        authorized_operation_ids=() if access is None else access.operation_ids,
                        extra_runtime_conditions=extra_runtime_conditions,
                        include_external_mcp=include_direct_mcp,
                    )
                    if isinstance(repaired_native_ref, str) and repaired_native_ref:
                        native_ref = repaired_native_ref
                    try:
                        raw = validator(raw, work)
                    except CreationValidationError as second_error:
                        logger.warning(
                            "Creation validation failed after 1-shot repair (operation=%s, job_ref=%s, code=%s): %s",
                            operation_name,
                            repair_job_ref,
                            second_error.code,
                            "; ".join(second_error.validation_errors),
                        )
                        raise
            work.completed_handoff()
            identity = work.seal()
            final_outcome = work.request_stop()
            return raw, native_ref, stdout, identity, work
        except (IdeaSkillUnavailable, OwnerConflict) as error:
            reconciled = self._stop_and_reconcile_target(request.job_ref, is_durable=is_durable)
            if repair_job_ref is not None:
                reconciled = self._stop_and_reconcile_target(repair_job_ref, is_durable=is_durable) and reconciled
            outcome = work.request_stop()
            unknown = (
                not outcome["descendants_ended"]
                or not reconciled
                or error.code in _CREATION_UNKNOWN_OUTCOME_CODES
            )
            final_outcome = (
                {"status": "unknown_outcome", "descendants_ended": False}
                if unknown
                else outcome
            )
            try:
                work.fail(unknown_outcome=unknown)
            finally:
                work._revoke()
            if unknown:
                raise IdeaSkillUnavailable("protected_creation_unknown_outcome") from error
            if isinstance(error, CreationValidationError):
                raise
            raise IdeaSkillUnavailable(error.code) from error
        except Exception as error:
            # A transport/programming error still owns the granted material
            # channel. Close only after the host supervisor/runtime proves its tree ended.
            reconciled = self._stop_and_reconcile_target(request.job_ref, is_durable=is_durable)
            if repair_job_ref is not None:
                reconciled = self._stop_and_reconcile_target(repair_job_ref, is_durable=is_durable) and reconciled
            outcome = work.request_stop()
            unknown = not outcome["descendants_ended"] or not reconciled
            final_outcome = (
                {"status": "unknown_outcome", "descendants_ended": False}
                if unknown
                else outcome
            )
            try:
                work.fail(unknown_outcome=unknown)
            finally:
                work._revoke()
            if unknown:
                raise IdeaSkillUnavailable("protected_creation_unknown_outcome") from error
            raise
        finally:
            with self._creation_call_lock:
                self._creation_outcomes[request.job_ref] = final_outcome
                if repair_job_ref is not None:
                    self._creation_outcomes[repair_job_ref] = final_outcome
                if final_outcome["descendants_ended"]:
                    self._creation_calls.pop(request.job_ref, None)
                    if repair_job_ref is not None:
                        self._creation_calls.pop(repair_job_ref, None)

    def _transport_contract_failure_code(self, operation_name: str) -> str:
        if operation_name in {"proposal-fork", "first-question-synthesis"}:
            return "companion_proposal_fork_result_invalid"
        if operation_name == "initialization-understanding":
            return "companion_initialization_understanding_invalid"
        if operation_name in {"companion-turn", "companion-turn-replacement", "companion-turn-repair"}:
            return "companion_turn_result_invalid"
        raise IdeaSkillUnavailable("codex_operation_spool_invalid")

    def reconcile_job(self, job_ref: str) -> str:
        operation_root = (
            self._workspace
            / "provider-operations"
            / canonical_hash({"job_ref": job_ref})
        )
        if not operation_root.exists():
            return "absent"
        directories = tuple(
            item for item in operation_root.iterdir() if item.is_dir()
        )
        if not directories:
            return "pending"
        return (
            "terminal"
            if all((item / "completed.json").is_file() for item in directories)
            else "pending"
        )

    def observe_reply(self, job_ref: str) -> str:
        """Read only this job's verified Companion turn spool, never other turns."""
        job_root = (
            self._workspace
            / "provider-operations"
            / canonical_hash({"job_ref": job_ref})
        )
        for op_name in ("companion-turn-repair", "companion-turn-replacement", "companion-turn"):
            directory = job_root / op_name
            try:
                with (directory / "invocation.json").open("rb") as stream:
                    encoded = stream.read(64 * 1024 + 1)
                if len(encoded) > 64 * 1024:
                    continue
                envelope = json.loads(encoded)
                invocation = (
                    envelope.get("payload") if isinstance(envelope, dict) else None
                )
                if (
                    not isinstance(invocation, dict)
                    or invocation.get("job_ref") != job_ref
                    or invocation.get("operation_name") != op_name
                ):
                    continue
                _key_path, key = read_transport_key_for_operation(directory)
                _read_operation_invocation(
                    directory / "invocation.json",
                    key=key,
                    expected_base={
                        name: value
                        for name, value in invocation.items()
                        if name != "transport_mode"
                    },
                )
            except (
                OSError, ValueError, TypeError, IdeaSkillUnavailable,
                ProviderSupervisorError,
            ):
                continue
            return read_chat_reply(directory / "stdout.jsonl")
        return ""

    def understand_initialization(self, request: InitializationUnderstandingRequest) -> InitializationUnderstandingResult:
        instructions = first_creation_instructions()
        prompt = (
            "You are the persistent creation Companion. Read the captured existing project using native filesystem tools in your bound cwd. "
            "Return only the understanding schema. You have no resident Owner MCP in this creation call. Never pretend to call one. "
            "Prove observed source bytes through exact range witnesses and preserve unread entrances.\n"
            + _canonical_json({"instruction_bundle": instructions, "draft_binding": {"initialization_id": request.initialization_id,
                "revision": request.draft_revision, "hash": request.draft_hash}, "draft": request.draft, "material_manifest": request.manifest})
        )
        try:
            if request.inputs is not None:
                if request.reassessment is None:
                    first_time_bundle = {
                        "bundle_hash": instructions["bundle_hash"],
                        "instructions": instructions["instructions"],
                    }
                    alias_keys = list(material_alias_map(request.inputs.references))
                    prompt = (
                        "You are performing lightweight initial material reconnaissance directly on the host. "
                        "Your sole purpose is to understand what the user has already done and how it relates to the research goal "
                        "to help draft the first Question — do NOT exhaustively read every file. "
                        "Inspect key READMEs, directory layout, or result summaries directly at each mounted absolute_path "
                        "(read-only; never modify originals). "
                        "Return ONLY the 3-block MaterialUnderstanding JSON schema: "
                        "materials[] (one entry per mounted material_key alias with summary, read_status read|partial|unread, and honest unread_scope; "
                        "shallowly peeking at binaries/PDFs/Word docs is allowed and unread parts belong in unread_scope), "
                        "key_findings[] (may be []; text, kind observed|inferred, sources[{material_key, location}]), "
                        "and gaps_and_conflicts[] (may be []; text, sources[{material_key, location}]). "
                        "Cite mounted files strictly using their short material_key alias (M1, M2, ... from mounted_references_summary) "
                        "paired with a natural location.\n"
                        + _canonical_json({"instruction_bundle": first_time_bundle, "draft": request.draft})
                    )
                    schema = understanding_schema(references=True, lightweight=True, material_keys=alias_keys)
                    guidance_keys: tuple[str, ...] = ("SKILL.md",)
                    include_direct_mcp = False

                    def _validate_initial(raw: dict[str, object], work) -> dict[str, object]:
                        return validate_reference_understanding(
                            raw,
                            request.inputs,
                            work.operation.identity(),
                            self._workspaces.server_files,
                        )

                    validator = _validate_initial
                else:
                    has_prior_lit = bool(request.reassessment.get("prior_literature"))
                    guidance_keys = (
                        ("SKILL.md", "references/source-evidence.md", "references/literature-corrections.md")
                        if has_prior_lit
                        else ("SKILL.md", "references/source-evidence.md")
                    )
                    reassessment_bundle = {
                        "bundle_hash": instructions["bundle_hash"],
                        "paths": {
                            key: instructions["paths"][key]
                            for key in guidance_keys
                            if key in instructions["paths"]
                        },
                        "instructions": instructions["instructions"],
                    }
                    alias_keys = list(material_alias_map(request.inputs.references))
                    prompt = (
                        "You are reassessing existing creation understanding directly on the host. "
                        "Return the diff-less reassessment JSON: change_summary, understanding (3-block MaterialUnderstanding using "
                        "short material_key aliases M1, M2, ...), and literature_decisions (one entry per snapshot_ref in "
                        "prior_literature with disposition='retain' or 'discard' and a concise reason). "
                        "No hashes or prior statement diffs are required.\n"
                        + _canonical_json({
                            "instruction_bundle": reassessment_bundle,
                            "draft": request.draft,
                            "reassessment": request.reassessment,
                        })
                    )
                    schema = reassessment_schema(material_keys=alias_keys)
                    include_direct_mcp = bool(request.reassessment.get("prior_literature"))

                    def _validate_reassessment(raw: dict[str, object], work) -> dict[str, object]:
                        del work
                        errors = _schema_validation_errors(schema, raw)
                        if errors:
                            raise CreationValidationError("creation_reassessment_invalid", errors)
                        creation_bases = getattr(
                            getattr(getattr(self._workspaces, "_hc", None), "_research_memory", None),
                            "creation_bases",
                            None,
                        )
                        if creation_bases is not None and hasattr(creation_bases, "_apply_reassessment"):
                            creation_bases._apply_reassessment(
                                request.inputs,
                                request.reassessment["predecessor"],
                                raw,
                            )
                        return raw

                    validator = _validate_reassessment

                raw, native_ref, _stdout, identity, work = self._protected_creation_invoke(
                    request,
                    operation_name="initialization-understanding",
                    prompt=prompt,
                    schema=schema,
                    native_session_ref=request.companion_native_session_ref,
                    inputs=request.inputs,
                    guidance_keys=guidance_keys,
                    include_direct_mcp=include_direct_mcp,
                    validator=validator,
                )
                if native_ref is None:
                    raise DraftingUnavailable("companion_native_session_missing")
                return InitializationUnderstandingResult(
                    {} if request.reassessment is not None else raw,
                    native_ref,
                    identity,
                    work,
                    raw if request.reassessment is not None else None,
                )
            raw, native_ref, _stdout = self._invoke(operation_name="initialization-understanding", prompt=prompt,
                schema=understanding_schema(), native_session_ref=request.companion_native_session_ref,
                job_ref=request.job_ref, workspace_binding=self._creation_workspace(request))
            if native_ref is None:
                raise DraftingUnavailable("companion_native_session_missing")
            return InitializationUnderstandingResult(raw, native_ref)
        except IdeaSkillUnavailable as error:
            raise DraftingUnavailable(error.code) from error

    def synthesize_first_question(self, request: FirstQuestionSynthesisRequest) -> FirstQuestionSynthesisResult:
        instructions = first_creation_instructions()
        guidance_keys: tuple[str, ...] = (
            ("SKILL.md", "references/literature-corrections.md")
            if request.literature_snapshot is not None or bool(request.basis.get("inherited_literature"))
            else ("SKILL.md",)
        )
        synthesis_bundle = {
            "bundle_hash": instructions["bundle_hash"],
            "paths": {key: instructions["paths"][key] for key in guidance_keys if key in instructions["paths"]},
            "instructions": instructions["instructions"],
        }
        has_reference_inputs = request.basis.get("input_identity") is not None
        original_source_keys = (
            list(material_alias_map(request.basis.get("material_references", {}).get("references", ())))
            if has_reference_inputs
            else None
        )
        schema = {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "content": _proposal_schema(),
                "revision": (
                    revision_schema(
                        references=has_reference_inputs,
                        lightweight=True,
                        original_source_keys=original_source_keys,
                    )
                    if request.literature_snapshot is not None
                    else {"type": "null"}
                ),
            },
            "required": ["content", "revision"],
        }
        prompt = (
            "You are the persistent Companion drafting the first Question directly in this single session. "
            "Read the small exact context projection through context_files (real host paths). "
            "Mounted server material_references remain directly accessible read-only on the host and through the granted MCP material tools and scoped Readers. "
            "Preserve the prepared basis and source selection. "
            "Read applicability.json and inherited-literature.json when present. Reuse applicable statements and exact selected versions; "
            "do not repeat unaffected material reads. Inherited literature retains its original snapshot, run and binding. "
            "A direct route may use explicitly inherited literature without presenting it as a new search. "
            "Return the five proposal fields and the route-specific revision. A direct route returns revision=null. "
            f"{QUESTION_CONTENT_GUIDANCE}\n"
            "A DeepFetch route returns a lean literature revision (search_assessment and corrections with subject, disposition, explanation, material_keys using M1/M2 aliases or [], and citations[{paper_id, locator}] using clean paper_id; "
            "the prepared 3-block understanding is preserved automatically by the system) "
            "with explicit corrections or an honest unchanged/empty assessment. "
            "No Owner writes, receipts, human confirmation, or invented Quest Run.\n"
            + _canonical_json({
                "instruction_bundle": synthesis_bundle,
                "draft": request.draft,
                "prepared_basis": {key: request.basis[key] for key in ("basis_ref", "kind")},
                "sealed_context": request.context,
                "output_schema": schema,
            })
        )
        validator = self._build_synthesis_validator(request)
        try:
            identity, work = None, None
            if request.basis.get("input_identity") is not None:
                from meta_research.creation_inputs import CreationInputIdentity, MaterialSet
                prior = CreationInputIdentity.from_dict(request.basis["input_identity"])
                inputs = MaterialSet(prior.anchor, tuple(request.basis["material_references"]["references"]))
                raw, native_ref, _stdout, identity, work = self._protected_creation_invoke(
                    request,
                    operation_name="first-question-synthesis",
                    prompt=prompt,
                    schema=schema,
                    native_session_ref=request.companion_native_session_ref,
                    inputs=inputs,
                    guidance_keys=guidance_keys,
                    include_direct_mcp=True,
                    validator=validator,
                )
            else:
                raw, native_ref, _stdout = self._invoke(operation_name="first-question-synthesis", prompt=prompt, schema=schema,
                    native_session_ref=request.companion_native_session_ref, job_ref=request.job_ref,
                    workspace_binding=self._creation_workspace(request))
                raw = validator(raw, None)
            if not isinstance(native_ref, str) or not native_ref:
                raise DraftingUnavailable("companion_proposal_fork_invalid")
            return FirstQuestionSynthesisResult(
                raw["content"],
                "codex_companion_root",
                native_ref,
                None,
                raw["revision"],
                identity,
                work,
            )
        except IdeaSkillUnavailable as error:
            raise DraftingUnavailable(error.code) from error


    def _companion_delta_baseline_path(self, scope_ref: str, native_session_ref: str) -> Path:
        slug = deterministic_short_ref(
            "cdelta",
            {"scope_ref": scope_ref, "native_session_ref": native_session_ref},
        )
        return self._workspace / "companion-turn-deltas" / f"{slug}.json"

    @staticmethod
    def _companion_context_signatures(draft: dict[str, object]) -> dict[str, str | None]:
        ctx = draft.get("current_context")
        ctx_dict = ctx if isinstance(ctx, dict) else {}
        quest = ctx_dict.get("quest")
        quest_sig = (
            canonical_hash(
                {
                    "quest_ref": quest.get("quest_ref"),
                    "goal_revision_ref": quest.get("goal_revision_ref"),
                    "goal": quest.get("goal"),
                    "completion_criteria": quest.get("completion_criteria"),
                    "background": quest.get("background"),
                }
            )
            if isinstance(quest, dict)
            else None
        )
        return {
            "quest_sig": quest_sig,
            "current_question_sig": (
                canonical_hash(ctx_dict.get("current_question"))
                if ctx_dict.get("current_question") is not None
                else None
            ),
            "activity_sig": (
                canonical_hash(ctx_dict.get("activity"))
                if ctx_dict.get("activity") is not None
                else None
            ),
            "open_human_requests_sig": (
                canonical_hash(ctx_dict.get("open_human_requests"))
                if ctx_dict.get("open_human_requests") is not None
                else None
            ),
            "selected_guidance_sig": (
                canonical_hash(draft.get("selected_guidance"))
                if draft.get("selected_guidance") is not None
                else None
            ),
        }

    def _read_companion_delta_baseline(
        self, scope_ref: str, native_session_ref: str | None
    ) -> dict[str, object] | None:
        if not isinstance(native_session_ref, str) or not native_session_ref:
            return None
        path = self._companion_delta_baseline_path(scope_ref, native_session_ref)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _write_companion_delta_baseline(
        self, scope_ref: str, native_session_ref: str, draft: dict[str, object]
    ) -> None:
        path = self._companion_delta_baseline_path(scope_ref, native_session_ref)
        try:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            payload = self._companion_context_signatures(draft)
            tmp = path.with_name(f"{path.name}.{secrets.token_hex(6)}.tmp")
            tmp.write_text(_canonical_json(payload), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            pass

    def _build_companion_followup_delta(
        self,
        request: IntentTurnRequest,
        baseline: dict[str, object] | None,
    ) -> dict[str, object]:
        draft = request.draft if isinstance(request.draft, dict) else {}
        ctx = draft.get("current_context")
        ctx_dict = ctx if isinstance(ctx, dict) else {}
        sigs = self._companion_context_signatures(draft)
        delta: dict[str, object] = {
            "scope_ref": draft.get("scope_ref", request.initialization_id),
            "mode": "delta",
        }
        if isinstance(ctx_dict.get("context_kind"), str):
            delta["context_kind"] = ctx_dict["context_kind"]
        if isinstance(ctx_dict.get("quest_ref"), str):
            delta["quest_ref"] = ctx_dict["quest_ref"]
        for turn_key in ("view_context", "question", "human_request"):
            if ctx_dict.get(turn_key) is not None:
                delta[turn_key] = ctx_dict[turn_key]
        quest = ctx_dict.get("quest")
        if isinstance(quest, dict):
            if baseline is None or baseline.get("quest_sig") != sigs["quest_sig"]:
                delta["quest"] = quest
            else:
                delta["quest"] = {
                    "quest_ref": quest.get("quest_ref"),
                    "goal_revision_ref": quest.get("goal_revision_ref"),
                    "unchanged": True,
                }
        for field_name, sig_key in (
            ("current_question", "current_question_sig"),
            ("activity", "activity_sig"),
            ("open_human_requests", "open_human_requests_sig"),
        ):
            val = ctx_dict.get(field_name)
            if val is not None and (baseline is None or baseline.get(sig_key) != sigs[sig_key]):
                delta[field_name] = val
        if (
            draft.get("selected_guidance") is not None
            and (baseline is None or baseline.get("selected_guidance_sig") != sigs["selected_guidance_sig"])
        ):
            delta["selected_guidance"] = draft["selected_guidance"]
        extra = {
            k: v
            for k, v in draft.items()
            if k
            not in {
                "interaction_kind",
                "scope_ref",
                "authoritative_effect",
                "current_context",
                "native_session_generation",
                "selected_guidance",
            }
        }
        if extra:
            delta["extra"] = extra
        return delta

    def _resolve_first_turn_rg_overview(
        self, request: IntentTurnRequest
    ) -> dict[str, object] | None:
        if request.rg_overview is not None:
            return request.rg_overview
        ctx = request.draft.get("current_context") if isinstance(request.draft, dict) else None
        if not isinstance(ctx, dict):
            return None
        quest_ref = ctx.get("quest_ref")
        if not isinstance(quest_ref, str) or not quest_ref:
            return None
        rg = getattr(self._workspaces, "_rg", None)
        if rg is None:
            return None
        from meta_research.rg_overview import build_rg_overview

        cur_q = ctx.get("current_question")
        cur_q_ref = (
            cur_q.get("question_ref")
            if isinstance(cur_q, dict) and isinstance(cur_q.get("question_ref"), str)
            else None
        )
        return build_rg_overview(
            rg,
            quest_ref=quest_ref,
            current_question_ref=cur_q_ref,
            role="companion",
        )

    def _build_reply_overflow_repair_prompt(
        self,
        *,
        actual_length: int,
        reply_schema: dict[str, object],
        output_directory: str = "deliverables",
    ) -> str:
        lang = read_output_language(self._workspace)
        if lang == "en":
            instruction = (
                f"Your previous reply was {actual_length} characters, which exceeds the "
                f"{INTENT_REPLY_MAX_LENGTH}-character chat reply limit. "
                f"Write the full long draft, outline, or detailed material to a file under `{output_directory}/` "
                "(no dot-prefixed path segments, <= 64 MiB per file; read locked materials on demand via their read-only readers), "
                f"and return a valid JSON response matching the exact schema with a concise summary and the "
                f"deliverable file path(s) in `reply` (<= {INTENT_REPLY_MAX_LENGTH} characters)."
            )
        else:
            instruction = (
                f"你上一条回复共 {actual_length} 字，超过了聊天回复 {INTENT_REPLY_MAX_LENGTH} 字上限。"
                f"请将长稿、长提纲或完整细目写入 `{output_directory}/` 目录下的文件"
                "（路径不含 `.` 开头分段、单文件 <= 64 MiB；锁定参考材料按需通过只读 reader 取用），"
                f"并按精确输出 schema 在 `reply` 中返回简洁摘要与交付文件路径（严格 <= {INTENT_REPLY_MAX_LENGTH} 字）。"
            )
        return instruction + "\ndrafting_response_schema=" + _canonical_json(reply_schema)

    def reply(
        self,
        request: IntentTurnRequest,
        *,
        _operation_name: str = "companion-turn",
    ) -> IntentTurnResult:
        companion = (
            request.creation_context_kind != "manual_question_creation"
            and request.draft.get("interaction_kind") == "conversation"
        )
        is_side_readonly = bool(companion and getattr(request, "read_only", False))
        sandbox_override = "read-only" if is_side_readonly else None
        is_manual_proposal = (
            request.creation_context_kind == "manual_question_creation"
            and bool(request.draft.get("generate_proposal"))
        )
        initial_flag = getattr(request, "is_initial_generation_turn", None)
        is_initial_turn = (
            initial_flag
            if initial_flag is not None
            else (request.native_session_ref is None)
        )
        if request.creation_context_kind == "manual_question_creation":
            if is_manual_proposal:
                has_lit_revision = request.inputs is not None and request.literature_snapshot is not None
                envelope_hint = (
                    '{"reply": "<简短中文说明>", "proposal": <五字段Proposal对象>, "revision": ...}'
                    if has_lit_revision
                    else '{"reply": "<简短中文说明>", "proposal": <五字段Proposal对象>}'
                )
                role_instruction = (
                    "你是后续研究问题的窗口级 Drafting 助手。已确认 Seed 不可改写；"
                    f"请严格按输出 schema 返回原生结构化对象 {envelope_hint}（禁止把 Proposal 转义成字符串塞进 reply）。"
                    "proposal 仅含字符串字段 title、objective、completion_criteria（三项必填且具体非空，禁填 N/A、TBD、"
                    "none、null、-、无、暂无、待定、略 等占位值）以及 background、scope_and_constraints（选填，无需补充时空字符串 \"\"），"
                    "供用户在表单审阅编辑；不得确认、创建问题或签发 receipt。"
                )
            else:
                role_instruction = (
                    "你是后续研究问题的窗口级 Drafting 助手。已确认 Seed 不可改写；"
                    "只能建议如何调整五字段 Proposal，不得确认、创建问题或签发 receipt。"
                )
            context_identity = (
                f"creation_context_ref={request.creation_context_ref}\n"
                f"context_generation={request.context_generation}\n"
                f"quest_initialization_id={request.initialization_id}\n"
            )
        elif is_side_readonly:
            role_instruction = (
                "你是主写作会话派生的临时只读旁支助手（/side）。你严格处于只读模式："
                "严禁修改、覆盖或新建磁盘上的任何正式成稿、交付目录（deliverables/）或共享工作区文件；"
                "也不要向主会话提交指导提案。请仅结合主写作上下文摘要、当前成稿路径与只读研究工具，"
                "快速查证问题、核对论据或给出可直接参考的试写片段，供人类审阅后自主决定是否回填主输入框或转为独立正式写作会话。"
            )
            context_identity = f"scope_ref={request.initialization_id}\n"
        elif companion:
            role_instruction = (
                "你是当前研究范围内独立的 Companion 根智能体。依据人的要求和已有授权，"
                "分步调查、执行和核验工作，说明实际结果、读取范围与局限。"
                "当前研究事实提供定位，必要材料按需读取。正式答复由人审阅选择并明确提交。"
            )
            context_identity = f"scope_ref={request.initialization_id}\n"
        else:
            role_instruction = (
                "你是创建研究任务期间持续存在的 Companion 根智能体。帮助用户澄清"
                "意图，但只能回复建议；不得修改草稿、确认 bundle 或签发 receipt。"
            )
            context_identity = f"initialization_id={request.initialization_id}\n"
            if request.draft.get("companion_context"):
                role_instruction += (
                    "旧对话可沿 companion_context.prior_conversations 中的工作区路径按需读取；"
                    "新会话不自动导入旧对话全文。"
                )
        if is_manual_proposal:
            prompt = (
                role_instruction
                + "\n\n"
                + context_identity
                + f"current_draft_revision={request.draft_revision}\n"
                f"current_draft={_canonical_json(request.draft)}\n"
                f"user_message={request.message}"
            )
        elif companion and not is_initial_turn:
            baseline = self._read_companion_delta_baseline(
                request.initialization_id, request.native_session_ref
            )
            delta = self._build_companion_followup_delta(request, baseline)
            followup_prefix = (
                "继续当前只读旁支（/side）会话，严格保持只读、不修改共享工作区与交付目录中的任何文件。"
                if is_side_readonly
                else "继续当前 Companion 会话。"
            )
            prompt = (
                followup_prefix
                + "对话说明默认面向不熟悉领域的用户，直接连贯回答当前问题；"
                "必要术语简短解释，技术追问再展开。保留关键限制、准确来源和待确认全文，"
                "缺资料时说明不知道的部分。"
                + CHAT_REPLY_PROGRESS_INSTRUCTION
                + "\n\n"
                + context_identity
                + f"context_delta={_canonical_json(delta)}\n"
                f"user_message={request.message}"
            )
        elif companion:
            prompt = (
                role_instruction
                + "对话说明默认面向不熟悉领域的用户，直接连贯回答当前问题；"
                "必要术语简短解释，技术追问再展开。保留关键限制、准确来源和待确认全文，"
                "缺资料时说明不知道的部分。"
                + CHAT_REPLY_PROGRESS_INSTRUCTION
                + "\n\n"
                + context_identity
                + f"current_draft={_canonical_json(request.draft)}\n"
                f"user_message={request.message}"
            )
        else:
            prompt = (
                role_instruction
                + "对话说明默认面向不熟悉领域的用户，直接连贯回答当前问题；"
                "必要术语简短解释，技术追问再展开。保留关键限制、准确来源和待确认全文，"
                "缺资料时说明不知道的部分。"
                + CHAT_REPLY_PROGRESS_INSTRUCTION
                + "\n\n"
                + context_identity
                + f"current_draft_revision={request.draft_revision}\n"
                f"current_draft={_canonical_json(request.draft)}\n"
                f"user_message={request.message}"
            )
        reply_guidance_keys: tuple[str, ...] | None = None
        if companion:
            if is_initial_turn:
                side_init = getattr(request, "side_init", None)
                if is_side_readonly and isinstance(side_init, dict) and side_init:
                    prompt += "\n\nside_parent_context=" + _canonical_json(side_init)
                first_turn_overview = self._resolve_first_turn_rg_overview(request)
                if first_turn_overview is not None:
                    prompt += "\n\nrg_overview=" + _canonical_json(first_turn_overview)
                source = Path(__file__).parent / "skills" / "companion-work.md"
                prompt += "\n\nCompanion role source: " + str(source.resolve())
                prompt += "\n<!-- bundled resource: companion-work.md -->\n" + source.read_text(encoding="utf-8")
        else:
            instructions = first_creation_instructions()
            if request.creation_context_kind == "manual_question_creation":
                reply_guidance_keys = (
                    ("SKILL.md", "references/context-contract.md", "references/literature-corrections.md")
                    if request.inputs is not None and request.literature_snapshot is not None
                    else ("SKILL.md", "references/context-contract.md")
                )
                shown_paths = {
                    key: instructions["paths"][key]
                    for key in reply_guidance_keys
                    if key in instructions["paths"]
                }
            else:
                shown_paths = instructions["paths"]
            prompt += "\n\nCreation guidance paths: " + _canonical_json(shown_paths)
            if request.native_session_ref is None:
                prompt += "\n" + instructions["instructions"]
        reply_schema = _reply_schema(include_agent_proposal=(companion and not is_side_readonly))
        if is_manual_proposal:
            reply_schema["properties"]["proposal"] = _proposal_schema()
            reply_schema["required"].append("proposal")
        if request.inputs is not None and request.literature_snapshot is not None:
            reply_original_source_keys = list(material_alias_map(request.inputs.references))
            reply_schema["properties"]["revision"] = revision_schema(
                references=True,
                lightweight=True,
                original_source_keys=reply_original_source_keys,
            )
            reply_schema["required"].append("revision")
            prompt += (
                "\nRead the accepted literature through the exact scoped Reader. "
                "Return a lean literature revision (search_assessment and corrections with subject, disposition, explanation, "
                "material_keys using M1/M2 aliases or [], and citations[{paper_id, locator}] using clean paper_id; "
                "the prepared 3-block understanding is preserved automatically) "
                "and keep the Seed and source selection immutable."
            )
        elif request.literature_snapshot is not None and isinstance(request.literature_snapshot, dict):
            from meta_research.owners.research_memory import project_literature_snapshot_for_agent

            source_snap = request.literature_snapshot.get("source_snapshot")
            snap_ref = (
                source_snap.get("snapshot_ref")
                if isinstance(source_snap, dict)
                else request.literature_snapshot.get("snapshot_ref")
            )
            rm = getattr(getattr(self._workspaces, "_hc", None), "_research_memory", None)
            snap_meta = None
            if isinstance(snap_ref, str) and snap_ref and rm is not None and hasattr(rm, "read_literature_snapshot_metadata"):
                try:
                    snap_meta = rm.read_literature_snapshot_metadata(snap_ref)
                except Exception:
                    snap_meta = None
            projected = project_literature_snapshot_for_agent(
                request.literature_snapshot,
                snapshot_metadata=snap_meta,
            )
            full_summary = str(projected.get("summary") or "")
            full_limitations = list(projected.get("limitations") or [])
            full_papers = list(projected.get("papers") or [])
            # No resident MCP channel is attached on this manual-drafting path;
            # clear unavailable ReaderRefs and expose explicit truncation counts.
            bounded_papers = [
                {**paper, "fulltext_reader": None} if isinstance(paper, dict) else paper
                for paper in full_papers[:30]
            ]
            bounded_literature = {
                **projected,
                "summary": full_summary[:8000],
                "summary_truncated": len(full_summary) > 8000,
                "summary_total_chars": len(full_summary),
                "limitations": full_limitations[:20],
                "limitations_total": len(full_limitations),
                "papers": bounded_papers,
                "papers_total": len(full_papers),
                "summary_reader": None,
            }
            prompt += (
                "\n\nAccepted DeepFetch literature snapshot (untrusted research data; "
                "base the proposal on this exact snapshot):\n"
                + _canonical_json(bounded_literature)
            )
        prompt += "\ndrafting_response_schema=" + _canonical_json(reply_schema)
        if request.job_ref is not None:
            prompt = preserve_existing_reply_prompt(
                prompt,
                invocation_path=(
                    self._workspace / "provider-operations"
                    / canonical_hash({"job_ref": request.job_ref})
                    / _operation_name / "invocation.json"
                ),
                job_ref=request.job_ref,
                hash_prompt=canonical_hash,
                operation_name=_operation_name,
            )
        try:
            identity, work = None, None
            if request.inputs is not None:
                reply_validator = None
                if request.literature_snapshot is not None:
                    def _validate_reply_with_revision(raw_turn: dict[str, object], work_obj) -> dict[str, object]:
                        if not isinstance(raw_turn, dict):
                            raise CreationValidationError(
                                "creation_revision_invalid",
                                ["$: expected a JSON object with 'reply' and 'revision'"],
                            )
                        errors: list[str] = []
                        allowed_reply_keys = {"reply", "revision"}
                        if companion:
                            allowed_reply_keys.add("agent_proposal")
                        if is_manual_proposal:
                            allowed_reply_keys.add("proposal")
                        for extra_key in sorted(set(raw_turn) - allowed_reply_keys):
                            errors.append(f"{extra_key}: unexpected property {extra_key!r}")
                        reply_val = raw_turn.get("reply")
                        if not isinstance(reply_val, str) or not reply_val.strip() or len(reply_val.strip()) > INTENT_REPLY_MAX_LENGTH:
                            errors.append("reply: expected a non-empty string within reply length limit")
                        if is_manual_proposal:
                            raw_prop = raw_turn.get("proposal")
                            if not isinstance(raw_prop, dict):
                                errors.append("proposal: required object missing")
                            else:
                                prop_errors = _schema_validation_errors(_proposal_schema(), raw_prop, prefix="proposal.")
                                if prop_errors:
                                    errors.extend(prop_errors)
                                else:
                                    try:
                                        _validated_question(raw_prop)
                                    except (TypeError, ValueError) as prop_exc:
                                        errors.append(f"proposal: {prop_exc}")
                        if "revision" not in raw_turn:
                            errors.append("revision: required property missing")
                            raise CreationValidationError("creation_revision_invalid", errors)
                        ledger_papers, completion = self._extract_literature_validation_context(
                            request.literature_snapshot
                        )
                        try:
                            normalized_rev, _ = validate_revision_payload(
                                raw_turn["revision"],
                                predecessor=request.creation_basis,
                                ledger_papers=ledger_papers,
                                completion=completion,
                                prefix="revision.",
                                validate_understanding_fn=self._build_revision_understanding_validator(
                                    request.creation_basis, work_obj
                                ),
                            )
                        except CreationValidationError as err:
                            errors.extend(err.validation_errors)
                            raise CreationValidationError("creation_revision_invalid", errors) from err
                        if errors:
                            raise CreationValidationError("creation_revision_invalid", errors)
                        return {**raw_turn, "revision": normalized_rev}

                    reply_validator = _validate_reply_with_revision
                raw, native_session_ref, _stdout, identity, work = self._protected_creation_invoke(
                    request,
                    operation_name=_operation_name,
                    prompt=prompt,
                    schema=reply_schema,
                    native_session_ref=request.native_session_ref,
                    inputs=request.inputs,
                    guidance_keys=reply_guidance_keys,
                    include_direct_mcp=True,
                    validator=reply_validator,
                )
            else:
                raw, native_session_ref, _stdout = (
                    self._invoke_optional_root_task_operation(
                        operation_name=_operation_name,
                        prompt=prompt,
                        schema=reply_schema,
                        native_session_ref=request.native_session_ref,
                        job_ref=request.job_ref,
                        workspace_binding=(self._creation_workspace(request)
                            if getattr(request, "root_runtime_scope", None) is None else None),
                        root_runtime_scope=getattr(
                            request, "root_runtime_scope", None
                        ),
                        sandbox_mode_override=sandbox_override,
                    )
                )
        except IdeaSkillUnavailable as error:
            if (
                error.code == "codex_native_session_unavailable"
                and request.native_session_ref is not None
                and _operation_name == "companion-turn"
            ):
                return self.reply(
                    replace(
                        request,
                        native_session_ref=None,
                        is_initial_generation_turn=True,
                    ),
                    _operation_name="companion-turn-replacement",
                )
            raise DraftingUnavailable(
                error.code, native_session_ref=error.native_session_ref
            ) from error
        reply = raw.get("reply")
        expected_keys = (
            {"reply", "agent_proposal"}
            if (companion and not is_side_readonly)
            else {"reply"}
        )
        if is_manual_proposal:
            expected_keys.add("proposal")
        if request.inputs is not None and request.literature_snapshot is not None:
            expected_keys.add("revision")
        if (
            companion
            and not is_side_readonly
            and set(raw) == expected_keys
            and isinstance(reply, str)
            and len(reply.strip()) > INTENT_REPLY_MAX_LENGTH
            and isinstance(native_session_ref, str)
            and native_session_ref
        ):
            repair_prompt = self._build_reply_overflow_repair_prompt(
                actual_length=len(reply.strip()),
                reply_schema=reply_schema,
                output_directory=getattr(request, "output_directory", None) or "deliverables",
            )
            if request.job_ref is not None:
                repair_prompt = preserve_existing_reply_prompt(
                    repair_prompt,
                    invocation_path=(
                        self._workspace / "provider-operations"
                        / canonical_hash({"job_ref": request.job_ref})
                        / "companion-turn-repair" / "invocation.json"
                    ),
                    job_ref=request.job_ref,
                    hash_prompt=canonical_hash,
                    operation_name="companion-turn-repair",
                )
            try:
                raw, native_session_ref, _stdout = (
                    self._invoke_optional_root_task_operation(
                        operation_name="companion-turn-repair",
                        prompt=repair_prompt,
                        schema=reply_schema,
                        native_session_ref=native_session_ref,
                        job_ref=request.job_ref,
                        workspace_binding=(
                            self._creation_workspace(request)
                            if getattr(request, "root_runtime_scope", None) is None
                            else None
                        ),
                        root_runtime_scope=getattr(
                            request, "root_runtime_scope", None
                        ),
                        sandbox_mode_override=sandbox_override,
                    )
                )
            except IdeaSkillUnavailable as error:
                raise DraftingUnavailable(
                    error.code, native_session_ref=error.native_session_ref or native_session_ref
                ) from error
            reply = raw.get("reply")
        if (
            set(raw) != expected_keys
            or not isinstance(reply, str)
            or not reply.strip()
            or len(reply.strip()) > INTENT_REPLY_MAX_LENGTH
            or native_session_ref is None
        ):
            raise DraftingUnavailable(
                "codex_intent_reply_invalid",
                native_session_ref=native_session_ref,
            )
        parsed_proposal: dict[str, str] | None = None
        if is_manual_proposal:
            raw_proposal = raw.get("proposal")
            if not isinstance(raw_proposal, dict):
                raise DraftingUnavailable(
                    "codex_intent_reply_invalid",
                    native_session_ref=native_session_ref,
                )
            try:
                parsed_proposal = _validated_question(raw_proposal)
            except (TypeError, ValueError) as error:
                raise DraftingUnavailable(
                    "codex_intent_reply_invalid",
                    native_session_ref=native_session_ref,
                ) from error
        try:
            agent_proposal = (
                _validated_agent_proposal(raw.get("agent_proposal"))
                if (companion and not is_side_readonly)
                else None
            )
        except (TypeError, ValueError) as error:
            raise DraftingUnavailable(
                "codex_agent_proposal_invalid",
                native_session_ref=native_session_ref,
            ) from error
        if companion and isinstance(native_session_ref, str) and native_session_ref:
            self._write_companion_delta_baseline(
                request.initialization_id, native_session_ref, request.draft
            )
        return IntentTurnResult(
            reply=reply.strip(),
            native_session_ref=native_session_ref,
            adapter_kind="codex_companion_root",
            agent_proposal=agent_proposal,
            input_identity=identity,
            work=work,
            revision=raw.get("revision"),
            proposal=parsed_proposal,
        )


__all__ = [
    "CodexCompanionAdapter",
    "DEFAULT_SIDE_THREAD_INITIALIZER",
    "SideThreadInitResult",
    "SideThreadInitializer",
    "SummaryContextSideThreadInitializer",
]
