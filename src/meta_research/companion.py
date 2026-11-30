from __future__ import annotations

import json
import os
import subprocess
import threading
from dataclasses import replace
from pathlib import Path
from typing import Callable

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
from meta_research.owners.common import OwnerConflict, canonical_hash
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
    InitializationUnderstandingRequest, InitializationUnderstandingResult,
    FirstQuestionSynthesisRequest, FirstQuestionSynthesisResult,
    first_creation_instructions, understanding_schema, revision_schema, reassessment_schema,
)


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
    "research_workspace.materials.copy.reconcile": {
        "effect_id": "<unique_effect_id>",
    },
    "research_memory.creation_basis.read": {
        "basis_ref": "<basis_ref>",
        "expected_basis_hash": "<basis_hash>",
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


class CodexCompanionAdapter(
    CodexIdeaSkillAdapter, ProposalDrafter, IntentDraftingProvider
):
    """One complete, persistent Companion Root and its short-lived proposal forks.

    Companion turns resume their generation's native Root Session; `/new`
    starts a fresh generation in the same workspace. A Proposal generation
    is not another narrow provider: the Companion must spawn exactly one fresh
    child with inherited context, wait for it, and return its schema-constrained
    draft.  A short child message points to the exact current materials already
    inherited.  The child identifier returned by spawn is terminal provenance
    only; a provider's canonical task path is retained when that is the exposed
    identifier, and is never used for resume.
    """

    _root_agent_kind = "companion"
    _reconciliation_operation_names = ("companion-turn", "proposal-fork", "initialization-understanding", "first-question-synthesis")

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
                from meta_research.protected_creation_runtime import ProtectedCreationError
                from meta_research.semantic_mcp import SemanticMcpError
                try:
                    ensure_companion_native_handoff(self, binding, native)
                except (OwnerConflict, ProtectedCreationError, SemanticMcpError) as error:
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
        cancel_runner = getattr(self._runner, "cancel_job", None)
        if callable(cancel_runner):
            try:
                cancel_runner(target_ref)
            except IdeaSkillUnavailable:
                ok = False
        if is_durable:
            try:
                if not self._reconcile_cancelled_job_spools(target_ref):
                    ok = False
            except IdeaSkillUnavailable:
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

    def _protected_creation_invoke(self, request, *, operation_name, prompt, schema, native_session_ref, inputs):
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
        guidance = first_creation_instructions()["paths"]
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
            access = work.channel(extra)
            mounted_summary = [
                {
                    "reference_ref": item["reference_ref"],
                    "absolute_path": item["source"]["absolute_path"],
                    "kind": item["source"]["kind"],
                }
                for item in inputs.references
            ]
            direct_mcp = {
                op_id: _CREATION_DIRECT_MCP_SHAPES[op_id]
                for op_id in access.operation_ids
                if op_id in _CREATION_DIRECT_MCP_SHAPES
            }
            prompt += "\n\nProtected creation binding and explicit guidance file locations:\n" + _canonical_json({
                "execution": work.execution_binding,
                "mounted_references_summary": mounted_summary,
                "material_references": inputs.as_dict(),
                "direct_mcp_operations": direct_mcp,
                "guidance_files": guidance,
                "context_files": context_files,
            })
            prompt += (
                "\nYou run directly on the host with full shell/Python tools and granted MCP operations. "
                "Registered mounted_references_summary / material_references are directly accessible at their host absolute_path "
                "(read-only originals; never modify originals in place) and also through direct_mcp_operations. "
                "You may call any listed MCP operation directly via tools.call(operation_id=..., arguments=...) without calling "
                "tools.catalog.page or tools.contracts.read first. "
                "Read guidance through guidance_files (exact host paths) and sealed context through context_files "
                "(keys preserve canonical manifest paths; values are host paths). "
                "You may freely inspect files directly on the host (ls, head, tail, wc, grep, python, etc.) "
                "or temporarily copy files into execution.work_directory to run inspection scripts (use-and-discard)."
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
                mcp_url=access.url,
                mcp_token=access.token,
                mcp_scope_binding_hash=access.scope_binding_hash,
                authorized_operation_ids=access.operation_ids,
                extra_runtime_conditions=extra_runtime_conditions,
            )
            work.completed_handoff()
            identity = work.seal()
            final_outcome = work.request_stop()
            return raw, native_ref, stdout, identity, work
        except (IdeaSkillUnavailable, OwnerConflict) as error:
            reconciled = self._stop_and_reconcile_target(request.job_ref, is_durable=is_durable)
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
            raise IdeaSkillUnavailable(error.code) from error
        except Exception as error:
            # A transport/programming error still owns the granted material
            # channel. Close only after the host supervisor/runtime proves its tree ended.
            reconciled = self._stop_and_reconcile_target(request.job_ref, is_durable=is_durable)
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
                if final_outcome["descendants_ended"]:
                    self._creation_calls.pop(request.job_ref, None)

    def _transport_contract_failure_code(self, operation_name: str) -> str:
        if operation_name in {"proposal-fork", "first-question-synthesis"}:
            return "companion_proposal_fork_result_invalid"
        if operation_name == "initialization-understanding":
            return "companion_initialization_understanding_invalid"
        if operation_name == "companion-turn":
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
        directory = (
            self._workspace
            / "provider-operations"
            / canonical_hash({"job_ref": job_ref})
            / "companion-turn"
        )
        try:
            with (directory / "invocation.json").open("rb") as stream:
                encoded = stream.read(64 * 1024 + 1)
            if len(encoded) > 64 * 1024:
                return ""
            envelope = json.loads(encoded)
            invocation = (
                envelope.get("payload") if isinstance(envelope, dict) else None
            )
            if (
                not isinstance(invocation, dict)
                or invocation.get("job_ref") != job_ref
                or invocation.get("operation_name") != "companion-turn"
            ):
                return ""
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
            return ""
        return read_chat_reply(directory / "stdout.jsonl")

    def understand_initialization(self, request: InitializationUnderstandingRequest) -> InitializationUnderstandingResult:
        instructions = first_creation_instructions()
        if request.repair_feedback is not None:
            prompt = (
                "Your previous initialization-understanding output failed schema/evidence validation. "
                "Fix ONLY the reported validation error using your existing session context and registered material manifest — "
                "do NOT re-scan files from scratch unless a needed citation is missing.\n"
                + _canonical_json({
                    "instruction_bundle": instructions,
                    "repair_feedback": request.repair_feedback,
                    "draft_binding": {
                        "initialization_id": request.initialization_id,
                        "revision": request.draft_revision,
                        "hash": request.draft_hash,
                    },
                    "draft": request.draft,
                    "material_manifest": request.manifest,
                })
            )
        else:
            prompt = (
                "You are the persistent creation Companion. Read the captured existing project using native filesystem tools in your bound cwd. "
                "Return only the understanding schema. You have no resident Owner MCP in this creation call. Never pretend to call one. "
                "Prove observed source bytes through exact range witnesses and preserve unread entrances.\n"
                + _canonical_json({"instruction_bundle": instructions, "draft_binding": {"initialization_id": request.initialization_id,
                    "revision": request.draft_revision, "hash": request.draft_hash}, "draft": request.draft, "material_manifest": request.manifest})
            )
        try:
            if request.inputs is not None:
                references_summary = [
                    {
                        "reference_ref": item["reference_ref"],
                        "absolute_path": item["source"]["absolute_path"],
                        "kind": item["source"]["kind"],
                    }
                    for item in request.inputs.references
                ]
                if request.repair_feedback is not None:
                    prompt = (
                        "Your previous initialization-understanding output failed schema/evidence validation. "
                        "Fix ONLY the reported validation error using your existing session context and the exact "
                        "registered references below — do NOT re-scan the directory from scratch unless a needed citation is missing. "
                        "Rules: (1) emit exactly one coverage entry per registered material_key (merge all inspected files under one "
                        "directory into its read_ranges); (2) for host-direct citations, prefer exact registered host absolute paths "
                        "(or exact registered reference_ref / host:<reference_ref>, or an existing MCP read_witness.witness_ref — "
                        "never alter or truncate 64-character hex hashes).\n"
                        + _canonical_json({
                            "instruction_bundle": instructions,
                            "repair_feedback": request.repair_feedback,
                            "registered_references": references_summary,
                            "draft": request.draft,
                            "reassessment": request.reassessment,
                        })
                    )
                else:
                    prompt = (
                        "You are performing lightweight initialization-understanding directly on the host. "
                        "Your sole purpose is to understand what the user has already done and how it relates to the research topic and direction to assist drafting the first Question — do NOT exhaustively read every file. "
                        "Leave selection empty ([]) by default: do NOT copy or ingest files into RM/RG just for understanding, because all mounted server paths stay persistently accessible throughout the Quest; only populate selection if the user explicitly asks to formally retain or ingest a specific file or artifact. "
                        "You have full host shell and Python tools plus granted MCP material tools; decide autonomously based on the actual files whether to inspect directly on the host, browse directories, or temporarily copy files into work_directory to run inspection scripts (use-and-discard). "
                        + (
                            "Return the reference understanding schema. For host-direct citations of directly inspected files, prefer readable mounted host absolute paths (exact registered absolute_path or a file path inside that mounted directory); exact registered reference_ref, host:<reference_ref>, and MCP read_witness.witness_ref are also valid, but never alter or truncate 64-character hex reference_ref strings. Emit exactly one coverage entry per registered material_key (merge multiple inspected files under one directory into its read_ranges) with a concrete location such as relative_path:lines. "
                            if request.reassessment is None
                            else "Return the reassessment delta using exact mounted host paths (preferred), registered reference_ref / host:<reference_ref>, or an MCP witness_ref for new reads, emitting exactly one additions.coverage entry per registered material_key. "
                        )
                        + "Preserve unread and partial entrances. A directory is never marked read merely because some children were inspected.\n"
                        + _canonical_json({"instruction_bundle": instructions, "draft": request.draft,
                            "reassessment": request.reassessment}))
                    if request.reassessment is not None:
                        prompt += ("\nJudge each prior statement's applicability and conditions. "
                            "Read only affected content. Explicitly inherit eligible MCP witnesses from evidence_facts with their original operation identity. "
                            "Host-direct citations (listed in host_cited_references) do not require inherited_evidence entries; "
                            "for retained statements on unchanged mounted references, preserve their host-direct citation in additions.coverage[ref].read_ranges (partial or read) rather than marking the reference unread. "
                            "Emit each inherited witness once, using eligible live_source for current reuse. Never emit the same witness "
                            "as both live_source and managed_history. Retain its selected exact version separately in inherited_selection_keys; "
                            "managed custody does not require a managed_history entry for a live witness. "
                            "Managed history supports historical statements, never current read coverage. Mark necessary first-Question "
                            "checks versus future research without a global waiting gate. Decide separately for every old literature snapshot. "
                            "Reuse selected exact versions instead of selecting them for intake again.")
                raw, native_ref, _stdout, identity, work = self._protected_creation_invoke(request,
                    operation_name="initialization-understanding", prompt=prompt,
                    schema=reassessment_schema() if request.reassessment is not None else understanding_schema(references=True),
                    native_session_ref=request.companion_native_session_ref, inputs=request.inputs)
                if native_ref is None:
                    raise DraftingUnavailable("companion_native_session_missing")
                return InitializationUnderstandingResult({} if request.reassessment is not None else raw, native_ref, identity, work,
                    raw if request.reassessment is not None else None)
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
        child_schema = {"type": "object", "additionalProperties": False, "properties": {
            "content": _proposal_schema(), "revision": revision_schema(references=request.basis.get("input_identity") is not None) if request.literature_snapshot is not None else {"type": "null"}},
            "required": ["content", "revision"]}
        schema = {"type": "object", "additionalProperties": False, "properties": {
            "proposal_fork_native_session_ref": {"type": "string", "minLength": 1},
            "result": child_schema}, "required": ["proposal_fork_native_session_ref", "result"]}
        child_prompt = (
            "Read the small exact context projection through context_files (real host paths). "
            "Mounted server material_references remain directly accessible read-only on the host and through the granted MCP material tools and scoped Readers. "
            "Preserve the prepared basis and source selection. "
            "Read applicability.json and inherited-literature.json when present. Reuse applicable statements and exact selected versions; "
            "do not repeat unaffected material reads. Inherited literature retains its original snapshot, run and binding. "
            "A direct route may use explicitly inherited literature without presenting it as a new search. "
            "Return the six proposal fields and the route-specific revision. A direct route returns revision=null. "
            f"{QUESTION_CONTENT_GUIDANCE}\n"
            "A DeepFetch route returns a complete literature revision with explicit corrections or an honest unchanged/empty assessment. "
            "No Owner writes, receipts, human confirmation, or invented Quest Run.\n"
            + _canonical_json({"instruction_bundle": instructions, "draft": request.draft,
                "prepared_basis": {key: request.basis[key] for key in ("basis_ref", "basis_hash", "kind")},
                "sealed_context": request.context, "output_schema": child_schema})
        )
        prompt = (
            "You are the persistent Companion. Call spawn_agent exactly once with fork_context=true for a fresh short-lived first Question drafter. "
            "Its short message points to BEGIN_FIRST_QUESTION_TASK through END_FIRST_QUESTION_TASK in inherited context. "
            "Save the actual child identifier returned by spawn, wait for its final result, validate it against the schema, "
            "and return {proposal_fork_native_session_ref,result}. Do not reuse an old proposal child. "
            "Keep the current parent session. The child owns content only.\nBEGIN_FIRST_QUESTION_TASK\n"
            + child_prompt + "\nEND_FIRST_QUESTION_TASK"
        )
        try:
            identity, work = None, None
            if request.basis.get("input_identity") is not None:
                from meta_research.creation_inputs import CreationInputIdentity, MaterialSet
                prior = CreationInputIdentity.from_dict(request.basis["input_identity"])
                inputs = MaterialSet(prior.anchor, tuple(request.basis["material_references"]["references"]))
                raw, native_ref, _stdout, identity, work = self._protected_creation_invoke(request,
                    operation_name="first-question-synthesis", prompt=prompt, schema=schema,
                    native_session_ref=request.companion_native_session_ref, inputs=inputs)
            else:
                raw, native_ref, _stdout = self._invoke(operation_name="first-question-synthesis", prompt=prompt, schema=schema,
                    native_session_ref=request.companion_native_session_ref, job_ref=request.job_ref,
                    workspace_binding=self._creation_workspace(request))
            from jsonschema import Draft202012Validator
            Draft202012Validator(schema).validate(raw)
            if native_ref is None or raw["proposal_fork_native_session_ref"] == native_ref:
                raise DraftingUnavailable("companion_proposal_fork_invalid")
            return FirstQuestionSynthesisResult(_validated_question(raw["result"]["content"]), "codex_companion_fork",
                native_ref, raw["proposal_fork_native_session_ref"], raw["result"]["revision"], identity, work)
        except IdeaSkillUnavailable as error:
            raise DraftingUnavailable(error.code) from error


    def reply(self, request: IntentTurnRequest) -> IntentTurnResult:
        companion = (
            request.creation_context_kind != "manual_question_creation"
            and request.draft.get("interaction_kind") == "conversation"
        )
        if request.creation_context_kind == "manual_question_creation":
            role_instruction = (
                "你是后续研究问题的窗口级 Drafting 助手。已确认 Seed 不可改写；"
                "只能建议如何调整六字段 Proposal，不得确认、创建问题或签发 receipt。"
            )
            context_identity = (
                f"creation_context_ref={request.creation_context_ref}\n"
                f"context_generation={request.context_generation}\n"
                f"quest_initialization_id={request.initialization_id}\n"
            )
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
        prompt = (
            role_instruction
            + "对话说明默认面向不熟悉领域的用户，直接连贯回答当前问题；"
            "必要术语简短解释，技术追问再展开。保留关键限制、准确来源和待确认全文，"
            "缺资料时说明不知道的部分。"
            + CHAT_REPLY_PROGRESS_INSTRUCTION
            + "\n\n"
            + context_identity
            + f"current_draft_revision={request.draft_revision}\n"
            f"current_draft_hash={request.draft_hash}\n"
            f"current_draft={_canonical_json(request.draft)}\n"
            f"user_message={request.message}"
        )
        if companion:
            source = Path(__file__).parent / "skills" / "companion-work.md"
            prompt += "\n\nCompanion role source: " + str(source.resolve())
            if request.native_session_ref is None:
                prompt += "\n<!-- bundled resource: companion-work.md -->\n" + source.read_text(encoding="utf-8")
        else:
            instructions = first_creation_instructions()
            prompt += "\n\nCreation guidance paths: " + _canonical_json(instructions["paths"])
            if request.native_session_ref is None:
                prompt += "\n" + instructions["instructions"]
        reply_schema = _reply_schema(include_agent_proposal=companion)
        if request.inputs is not None and request.literature_snapshot is not None:
            reply_schema["properties"]["revision"] = revision_schema(references=True)
            reply_schema["required"].append("revision")
            prompt += "\nRead the accepted literature through the exact scoped Reader. Return a complete understanding revision and honest source-backed corrections; keep the Seed and source selection immutable."
        prompt += "\ndrafting_response_schema=" + _canonical_json(reply_schema)
        if request.job_ref is not None:
            prompt = preserve_existing_reply_prompt(
                prompt,
                invocation_path=(
                    self._workspace / "provider-operations"
                    / canonical_hash({"job_ref": request.job_ref})
                    / "companion-turn" / "invocation.json"
                ),
                job_ref=request.job_ref,
                hash_prompt=canonical_hash,
                operation_name="companion-turn",
            )
        try:
            identity, work = None, None
            if request.inputs is not None:
                raw, native_session_ref, _stdout, identity, work = self._protected_creation_invoke(request,
                    operation_name="companion-turn", prompt=prompt,
                    schema=reply_schema, native_session_ref=request.native_session_ref,
                    inputs=request.inputs)
            else:
                raw, native_session_ref, _stdout = (
                    self._invoke_optional_root_task_operation(
                        operation_name="companion-turn",
                        prompt=prompt,
                        schema=reply_schema,
                        native_session_ref=request.native_session_ref,
                        job_ref=request.job_ref,
                        workspace_binding=(self._creation_workspace(request)
                            if getattr(request, "root_runtime_scope", None) is None else None),
                        root_runtime_scope=getattr(
                            request, "root_runtime_scope", None
                        ),
                    )
                )
        except IdeaSkillUnavailable as error:
            raise DraftingUnavailable(
                error.code, native_session_ref=error.native_session_ref
            ) from error
        reply = raw.get("reply")
        expected_keys = {"reply", "agent_proposal"} if companion else {"reply"}
        if request.inputs is not None and request.literature_snapshot is not None:
            expected_keys.add("revision")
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
        try:
            agent_proposal = (
                _validated_agent_proposal(raw.get("agent_proposal"))
                if companion
                else None
            )
        except (TypeError, ValueError) as error:
            raise DraftingUnavailable(
                "codex_agent_proposal_invalid",
                native_session_ref=native_session_ref,
            ) from error
        return IntentTurnResult(
            reply=reply.strip(),
            native_session_ref=native_session_ref,
            adapter_kind="codex_companion_root",
            agent_proposal=agent_proposal,
            input_identity=identity,
            work=work,
            revision=raw.get("revision"),
        )


__all__ = ["CodexCompanionAdapter"]
