"""Invoke the selected text protocol with Q4 pre-call billing ledger and Q5 accurate errors.

Companion/Codex owns research, splitting/continuation on context_overflow or output_truncated,
and file delivery. This module NEVER runs a system-side input auto-shrinking retry loop.
"""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import urllib.error
import urllib.request
from pydantic import ValidationError

from meta_research.billable_call_ledger import (
    ExternalBillableCallLedger,
    mark_billable_ledger_degraded,
)
from meta_research.companion_writing import ContentModel, validate_content_endpoint
from meta_research.errors import (
    ContractViolation,
    DomainRejected,
    InfrastructureFailure,
    ProtocolViolation,
)
from meta_research.owners.common import OwnerConflict, canonical_hash

_MAX_PAYLOAD_BYTES = 8 * 1024 * 1024
_MAX_ERROR_BODY_BYTES = 64 * 1024

_CONTEXT_OVERFLOW_CODES = frozenset({
    "context_length_exceeded",
    "max_tokens_exceeded",
    "string_above_max_length",
})
_CONTEXT_OVERFLOW_MARKERS = (
    "context_length_exceeded",
    "maximum context length",
    "prompt is too long",
    "exceeds the context",
    "exceed context",
    "context window",
    "too many tokens",
    "input tokens exceed",
    "input is too long",
    "request too large",
    "token limit",
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        # A configured endpoint never delegates its credential to another URL.
        return None


def _open_content_model(request, *, timeout):
    return urllib.request.build_opener(_NoRedirect()).open(request, timeout=timeout)


def _configuration(selection, env, credentials, quest_ref):
    if isinstance(selection, str):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", selection):
            raise ContractViolation(
                "input.invalid",
                path=("config_ref",),
                message="configuration_invalid: config_ref must match ^[A-Za-z0-9_-]{1,64}$.",
            )
        try:
            config = json.loads(Path(env["META_RESEARCH_CONTENT_MODELS"]).read_text(encoding="utf-8"))[selection]
            if not isinstance(config, dict):
                raise ValueError()
            endpoint, model = config["endpoint"], config["model"]
            validate_content_endpoint(endpoint)
            key = env[config["api_key_env"]]
            protocol = config.get("protocol", "openai_chat_completions")
            if protocol not in {"openai_chat_completions", "openai_responses", "anthropic_messages"}:
                raise ValueError()
            if (
                not isinstance(model, str)
                or not model.strip()
                or not isinstance(key, str)
                or not key
                or any(ord(c) < 32 or ord(c) > 126 for c in key)
                or (config.get("instructions") is not None and not isinstance(config["instructions"], str))
            ):
                raise ValueError()
            return endpoint, model, protocol, key, config.get("instructions")
        except (KeyError, OSError, TypeError, ValueError):
            raise ProtocolViolation(
                "capability.unavailable",
                detail_kind="not_registered",
                message="configuration_unavailable: config_ref has no usable configuration; no provider call ran.",
            ) from None
    try:
        selected = ContentModel.model_validate(selection)
    except ValueError:
        raise ContractViolation(
            "input.invalid",
            path=("model",),
            message="configuration_invalid: model must be a valid task_api selection.",
        ) from None
    if selected.kind != "task_api":
        raise ContractViolation(
            "input.invalid",
            path=("model", "kind"),
            message="configuration_invalid: model.kind must be 'task_api'.",
        )
    key = (
        None
        if credentials is None
        else credentials.resolve(
            selected.api_key_ref,
            quest_ref=quest_ref,
            endpoint=selected.endpoint,
            model=selected.model,
        )
    )
    if key is None:
        try:
            entry = json.loads(
                Path(env["META_RESEARCH_CONTENT_CREDENTIALS"]).read_text(encoding="utf-8")
            )[selected.api_key_ref]
        except (KeyError, OSError, TypeError, ValueError):
            raise InfrastructureFailure(
                "provider.failed",
                detail_kind="auth_failed",
                effect_status="rejected",
                message="credential_unavailable: no usable restricted credential is available; no provider call ran.",
            ) from None
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("endpoints"), list)
            or selected.endpoint not in entry["endpoints"]
            or any(name in entry and not isinstance(entry[name], list) for name in ("models", "quest_refs"))
            or ("models" in entry and selected.model not in entry["models"])
            or ("quest_refs" in entry and quest_ref not in entry["quest_refs"])
        ):
            raise DomainRejected(
                "access.denied",
                detail_kind="scope_mismatch",
                path=("model", "api_key_ref"),
                message="credential_scope_denied: credential does not authorize this Quest, endpoint, or model; no provider call ran.",
            )
        try:
            key = env[entry["api_key_env"]]
        except (KeyError, TypeError):
            raise InfrastructureFailure(
                "provider.failed",
                detail_kind="auth_failed",
                effect_status="rejected",
                message="credential_unavailable: credential environment variable is missing; no provider call ran.",
            ) from None
    if not isinstance(key, str) or not key or any(ord(c) < 32 or ord(c) > 126 for c in key):
        raise InfrastructureFailure(
            "provider.failed",
            detail_kind="auth_failed",
            effect_status="rejected",
            message="credential_unavailable: resolved credential is empty or malformed; no provider call ran.",
        )
    return selected.endpoint, selected.model, selected.protocol, key, selected.instructions


def _is_context_overflow(http_status: int, raw_body: bytes) -> bool:
    if http_status == 413:
        return True
    if http_status not in {400, 422} or not raw_body:
        return False
    text_lower = raw_body.decode("utf-8", errors="replace").lower()
    try:
        parsed = json.loads(text_lower)
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        err = parsed.get("error") if isinstance(parsed.get("error"), dict) else parsed
        code = err.get("code") if isinstance(err, dict) else None
        if isinstance(code, str) and code in _CONTEXT_OVERFLOW_CODES:
            return True
    return any(marker in text_lower for marker in _CONTEXT_OVERFLOW_MARKERS)


def _output_truncated_error(detail: str) -> ProtocolViolation:
    return ProtocolViolation(
        "output.invalid",
        detail_kind="output_truncated",
        effect_status="not_started",
        message=(
            f"output_truncated: {detail}; partial output withheld. "
            "Split the section or continue in a follow-up request."
        ),
    )


def _invalid_response_error() -> ProtocolViolation:
    return ProtocolViolation(
        "output.invalid",
        effect_status="not_started",
        message=(
            "invalid_response: provider did not return complete, nonempty text "
            "matching the selected protocol (or refused / echoed credentials)."
        ),
    )


def _response_text(value: object, protocol: str) -> str:
    if not isinstance(value, dict):
        raise _invalid_response_error()
    if protocol == "openai_chat_completions":
        choices = value.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise _invalid_response_error()
        choice = choices[0]
        finish_reason = choice.get("finish_reason")
        if finish_reason == "length":
            raise _output_truncated_error("OpenAI Chat Completions hit finish_reason='length'")
        if finish_reason not in {None, "stop"}:
            raise _invalid_response_error()
        msg = choice.get("message")
        if not isinstance(msg, dict) or msg.get("refusal"):
            raise _invalid_response_error()
        content = msg.get("content")
        if not isinstance(content, str):
            raise _invalid_response_error()
        return content

    if protocol == "openai_responses":
        status = value.get("status")
        if status == "incomplete":
            details = value.get("incomplete_details")
            if isinstance(details, dict) and details.get("reason") == "max_output_tokens":
                raise _output_truncated_error(
                    "OpenAI Responses returned status='incomplete' with reason='max_output_tokens'"
                )
            raise _invalid_response_error()
        if status != "completed" or value.get("error"):
            raise _invalid_response_error()
        output = value.get("output")
        if not isinstance(output, list):
            raise _invalid_response_error()
        texts: list[str] = []
        for item in output:
            if not isinstance(item, dict):
                raise _invalid_response_error()
            if item.get("type") != "message":
                continue
            content_blocks = item.get("content")
            if not isinstance(content_blocks, list):
                raise _invalid_response_error()
            for block in content_blocks:
                if not isinstance(block, dict) or block.get("type") != "output_text":
                    raise _invalid_response_error()
                block_text = block.get("text")
                if not isinstance(block_text, str):
                    raise _invalid_response_error()
                texts.append(block_text)
        return "\n".join(texts)

    # anthropic_messages
    stop_reason = value.get("stop_reason")
    if stop_reason == "max_tokens":
        raise _output_truncated_error("Anthropic Messages hit stop_reason='max_tokens'")
    if stop_reason != "end_turn":
        raise _invalid_response_error()
    blocks = value.get("content")
    if not isinstance(blocks, list):
        raise _invalid_response_error()
    texts = []
    for block in blocks:
        if not isinstance(block, dict):
            raise _invalid_response_error()
        block_type = block.get("type")
        if block_type in {"thinking", "redacted_thinking"}:
            continue
        if block_type != "text":
            raise _invalid_response_error()
        block_text = block.get("text")
        if not isinstance(block_text, str):
            raise _invalid_response_error()
        texts.append(block_text)
    return "\n".join(texts)


def generate(
    config_ref: str | dict,
    request: dict,
    *,
    environment=None,
    opener=None,
    credentials=None,
    quest_ref=None,
) -> str:
    env = os.environ if environment is None else environment
    opener = _open_content_model if opener is None else opener
    endpoint, model, protocol, key, instructions = _configuration(config_ref, env, credentials, quest_ref)
    if not isinstance(request, dict):
        raise ContractViolation(
            "input.invalid",
            path=("messages",),
            message="request_invalid: request must be a JSON object with messages.",
        )
    messages = request.get("messages")
    if (
        set(request) != {"messages"}
        or not isinstance(messages, list)
        or not messages
        or any(
            not isinstance(item, dict)
            or set(item) != {"role", "content"}
            or item["role"] not in {"system", "user", "assistant"}
            or not isinstance(item["content"], str)
            for item in messages
        )
    ):
        raise ContractViolation(
            "input.invalid",
            path=("messages",),
            message="request_invalid: messages must be nonempty with only role (system/user/assistant) and text content.",
        )
    messages = list(messages)
    if instructions:
        messages.insert(0, {"role": "system", "content": instructions})
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
    if protocol == "openai_responses":
        payload = {"model": model, "input": messages}
    elif protocol == "anthropic_messages":
        payload = {
            "model": model,
            "max_tokens": 8192,
            "messages": [item for item in messages if item["role"] != "system"],
        }
        system = "\n\n".join(item["content"] for item in messages if item["role"] == "system")
        if system:
            payload["system"] = system
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"}
    else:
        payload = {"model": model, "messages": messages}
    body = json.dumps(payload).encode("utf-8")
    if len(body) > _MAX_PAYLOAD_BYTES:
        raise ContractViolation(
            "input.invalid",
            detail_kind="payload_too_large",
            path=("messages",),
            message="request_too_large: encoded request payload exceeds 8 MiB.",
        )
    call = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    try:
        with opener(call, timeout=180) as response:
            raw = response.read(_MAX_PAYLOAD_BYTES + 1)
    except urllib.error.HTTPError as error:
        try:
            err_body = error.read(_MAX_ERROR_BODY_BYTES)
        except Exception:
            err_body = b""
        finally:
            error.close()
        status = int(error.code)
        if status == 401:
            raise InfrastructureFailure(
                "provider.failed",
                detail_kind="auth_failed",
                http_status=401,
                effect_status="rejected",
                message="authentication_failed: provider rejected the configured credentials.",
            ) from None
        if status == 403:
            raise InfrastructureFailure(
                "provider.failed",
                detail_kind="auth_failed",
                http_status=403,
                effect_status="rejected",
                message="authorization_denied: provider denied access to the selected model.",
            ) from None
        if status == 429:
            raise InfrastructureFailure(
                "resource.exhausted",
                detail_kind="rate_limited",
                http_status=429,
                effect_status="not_started",
                message="rate_limited: provider rate or quota limit was reached.",
            ) from None
        if status in {408, 504}:
            raise InfrastructureFailure(
                "provider.failed",
                detail_kind="timeout",
                http_status=status,
                effect_status="unknown",
                message="timeout: provider or gateway timed out; external generation outcome is unknown.",
            ) from None
        if status >= 500:
            raise InfrastructureFailure(
                "provider.failed",
                detail_kind="transient_5xx",
                http_status=status,
                effect_status="not_started",
                message="service_unavailable: provider returned a server failure.",
            ) from None
        if 300 <= status < 400:
            raise ProtocolViolation(
                "protocol.invalid",
                http_status=status,
                effect_status="not_started",
                message="endpoint_redirect_rejected: configured endpoint redirected the request; credentials were not forwarded.",
            ) from None
        if status in {404, 405, 410, 415}:
            raise ProtocolViolation(
                "protocol.invalid",
                http_status=status,
                effect_status="not_started",
                message="configuration_rejected: endpoint, model, method, or media type was rejected.",
            ) from None
        if _is_context_overflow(status, err_body):
            raise InfrastructureFailure(
                "provider.failed",
                detail_kind="context_overflow",
                http_status=status,
                effect_status="not_started",
                path=("messages",),
                message=(
                    "context_overflow: input exceeds the selected model's context window. "
                    "Trim or split the prompt and invoke again."
                ),
            ) from None
        raise ContractViolation(
            "input.invalid",
            http_status=status,
            path=("messages",),
            message="request_rejected: provider rejected the request payload.",
        ) from None
    except http.client.IncompleteRead:
        raise InfrastructureFailure(
            "provider.failed",
            detail_kind="timeout",
            effect_status="unknown",
            message="incomplete_response: HTTP transfer ended before completion; external generation outcome is unknown.",
        ) from None
    except (urllib.error.URLError, OSError) as error:
        timed_out = isinstance(error, TimeoutError) or isinstance(getattr(error, "reason", None), TimeoutError)
        raise InfrastructureFailure(
            "provider.failed",
            detail_kind="timeout",
            effect_status="unknown",
            message=(
                "timeout: provider timed out; external generation outcome is unknown."
                if timed_out
                else "unreachable: provider connection failed; external generation outcome is unknown."
            ),
        ) from None

    if len(raw) > _MAX_PAYLOAD_BYTES:
        raise InfrastructureFailure(
            "provider.failed",
            detail_kind="timeout",
            effect_status="unknown",
            message="incomplete_response: provider response exceeded 8 MiB limit; external generation outcome is unknown.",
        )
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        # Chunked transfer EOF mid-JSON or mid-UTF-8 multibyte character is an indeterminate transport truncation, never a safe retry.
        raise InfrastructureFailure(
            "provider.failed",
            detail_kind="timeout",
            effect_status="unknown",
            message="incomplete_response: provider JSON response truncated before EOF; external generation outcome is unknown.",
        ) from None

    result = _response_text(parsed, protocol)
    if not isinstance(result, str) or not result.strip() or key in result:
        raise _invalid_response_error()
    return result


def _best_effort_finish_ledger(
    ledger: ExternalBillableCallLedger | None,
    call_ref: str | None,
    state: str,
) -> None:
    if ledger is None or call_ref is None:
        return
    try:
        ledger.finish_call(call_ref, state)
    except (OSError, sqlite3.Error) as error:
        mark_billable_ledger_degraded(f"writing_content_finish_{state}:{type(error).__name__}")


def content_model_operation(
    agent_runtime,
    human_collaboration=None,
    credentials=None,
    *,
    billable_ledger: ExternalBillableCallLedger | None = None,
):
    """The daemon retains credentials; the native assistant receives only text."""
    from meta_research.semantic_mcp import SemanticOperation

    resolved_ledger = billable_ledger
    if resolved_ledger is None and credentials is not None:
        cred_root = getattr(credentials, "_root", None)
        if cred_root is not None:
            resolved_ledger = ExternalBillableCallLedger(
                Path(cred_root) / "external-mcp" / "billable_calls.sqlite3"
            )

    def _scope_key(context, scope: dict[str, object]) -> str:
        if context.root_kind == "target":
            target_ref = scope.get("target_ref")
            if isinstance(target_ref, str) and target_ref:
                return f"target:{target_ref}"
        if context.root_kind == "companion":
            return f"companion:{context.run_ref}"
        return f"{context.root_kind}:{context.run_ref}"

    def call(context, arguments):
        scope = agent_runtime.verify_root_agent_runtime_scope(
            root_kind=context.root_kind,
            run_ref=context.run_ref,
            attempt_ref=context.attempt_ref,
            root_session_ref=context.root_session_ref,
            fence_ref=context.fence_ref,
            runtime_binding_hash=context.capability_binding_hash,
        )
        if "config_ref" in arguments and "model" in arguments:
            raise DomainRejected(
                "precondition.failed",
                path=("config_ref",),
                message="selection_mismatch: pass either config_ref or model, not both.",
            )
        selection = arguments.get("model", arguments.get("config_ref"))
        bound = (
            human_collaboration.query_companion_writing_model(context.run_ref)
            if context.root_kind == "companion" and human_collaboration is not None
            else None
        )
        if bound is not None:
            try:
                chosen = ContentModel.model_validate(bound)
            except ValidationError:
                raise ContractViolation(
                    "input.invalid",
                    path=("model",),
                    message="configuration_invalid: bound Writing model configuration is invalid.",
                ) from None
            if chosen.kind == "current":
                raise DomainRejected(
                    "precondition.failed",
                    message="selection_mismatch: current Writing session is bound to kind='current'.",
                )
            expected = (
                chosen.config_ref
                if chosen.kind == "configured_api"
                else chosen.model_dump(exclude_none=True)
            )
            if selection is not None:
                try:
                    actual = (
                        ContentModel.model_validate(selection).model_dump(exclude_none=True)
                        if isinstance(selection, dict)
                        else selection
                    )
                except ValidationError:
                    raise ContractViolation(
                        "input.invalid",
                        path=("model",),
                        message="configuration_invalid: model selection failed validation.",
                    ) from None
                if actual != expected:
                    raise DomainRejected(
                        "precondition.failed",
                        path=("model",),
                        message="selection_mismatch: selection does not match the bound Writing model.",
                    )
            selection = expected
        if selection is None:
            raise ContractViolation(
                "input.invalid",
                path=("config_ref",),
                message="configuration_invalid: config_ref or model is required.",
            )

        # Validate configuration and request shape BEFORE reserving a billable call row so
        # preflight validation errors never pollute the pre-send billing ledger.
        messages_arg = arguments.get("messages")
        if (
            not isinstance(messages_arg, list)
            or not messages_arg
            or any(
                not isinstance(item, dict)
                or set(item) != {"role", "content"}
                or item["role"] not in {"system", "user", "assistant"}
                or not isinstance(item["content"], str)
                for item in messages_arg
            )
        ):
            raise ContractViolation(
                "input.invalid",
                path=("messages",),
                message="request_invalid: messages must be nonempty with only role and content.",
            )
        _configuration(selection, os.environ, credentials, scope.get("quest_ref"))

        call_ref: str | None = None
        if resolved_ledger is not None:
            scope_key = _scope_key(context, scope)
            req_hash = canonical_hash({"selection": selection, "messages": messages_arg})
            verified_ref = arguments.get("verified_unresolved_call_ref")
            if isinstance(verified_ref, str) and verified_ref:
                resolved = resolved_ledger.resolve_unresolved_call(
                    call_ref=verified_ref,
                    scope_ref=scope_key,
                    service_id="writing_content",
                    tool_name="assistant.content.generate",
                    request_hash=req_hash,
                )
                if not resolved:
                    raise DomainRejected(
                        "precondition.failed",
                        path=("verified_unresolved_call_ref",),
                        message=(
                            "unresolved_call_ref_mismatch: no matching unresolved billable call "
                            "exists for this scope and request."
                        ),
                    )
            allowed, call_ref = resolved_ledger.begin_call(
                scope_ref=scope_key,
                service_id="writing_content",
                tool_name="assistant.content.generate",
                request_hash=req_hash,
            )
            if not allowed:
                raise InfrastructureFailure(
                    "provider.failed",
                    detail_kind="timeout",
                    effect_status="unknown",
                    message=(
                        f"billable_call_unresolved: prior call {call_ref} has unknown outcome for this request. "
                        f"Verify provider records and existing draft before retrying with "
                        f"verified_unresolved_call_ref='{call_ref}'."
                    ),
                )

        try:
            result = generate(
                selection,
                {"messages": messages_arg},
                credentials=credentials,
                quest_ref=scope.get("quest_ref"),
            )
        except Exception as error:
            is_core = isinstance(
                error,
                (ContractViolation, DomainRejected, ProtocolViolation, InfrastructureFailure),
            )
            if getattr(error, "effect_status", None) == "unknown" or not is_core:
                _best_effort_finish_ledger(resolved_ledger, call_ref, "unknown")
                if is_core and call_ref is not None:
                    base_msg = (getattr(error, "message", None) or str(error)).rstrip()
                    if call_ref not in base_msg:
                        error.message = (
                            f"{base_msg} Unresolved billable call_ref={call_ref}; verify provider records "
                            f"and existing draft before retrying with verified_unresolved_call_ref='{call_ref}'."
                        )
            else:
                _best_effort_finish_ledger(resolved_ledger, call_ref, "completed_error")
            raise

        # Cancellation/recovery can rotate the fence while a provider responds.
        # Its external work may have happened; mark ledger unknown and withhold delivery.
        try:
            agent_runtime.verify_root_agent_runtime_scope(
                root_kind=context.root_kind,
                run_ref=context.run_ref,
                attempt_ref=context.attempt_ref,
                root_session_ref=context.root_session_ref,
                fence_ref=context.fence_ref,
                runtime_binding_hash=context.capability_binding_hash,
            )
        except OwnerConflict:
            _best_effort_finish_ledger(resolved_ledger, call_ref, "unknown")
            handle_note = (
                f" Unresolved billable call_ref={call_ref}; verify provider records "
                f"and existing draft before retrying with verified_unresolved_call_ref='{call_ref}'."
                if call_ref is not None
                else ""
            )
            raise DomainRejected(
                "fence.stale",
                effect_status="unknown",
                message=(
                    "fence_stale_after_send: task fence rotated while provider responded; "
                    f"external effect is unknown and output was withheld.{handle_note}"
                ),
            ) from None

        # Valid paid text received and fence verified: record ledger completion best-effort
        # so a lock or disk-full failure NEVER discards already-paid valid text.
        _best_effort_finish_ledger(resolved_ledger, call_ref, "completed")
        return {
            **({"config_ref": selection} if isinstance(selection, str) else {"model": selection}),
            "content": result,
        }

    def _has_usable_env_config(quest_ref):
        models_path = os.environ.get("META_RESEARCH_CONTENT_MODELS")
        if models_path:
            try:
                configs = json.loads(Path(models_path).read_text(encoding="utf-8"))
                if isinstance(configs, dict):
                    for config_ref in configs:
                        if not isinstance(config_ref, str):
                            continue
                        try:
                            _configuration(config_ref, os.environ, None, quest_ref)
                            return True
                        except (ContractViolation, DomainRejected, ProtocolViolation, InfrastructureFailure):
                            continue
            except (OSError, ValueError):
                pass
        creds_path = os.environ.get("META_RESEARCH_CONTENT_CREDENTIALS")
        if creds_path:
            try:
                entries = json.loads(Path(creds_path).read_text(encoding="utf-8"))
                if isinstance(entries, dict):
                    for entry in entries.values():
                        if (
                            not isinstance(entry, dict)
                            or not isinstance(entry.get("endpoints"), list)
                            or not entry["endpoints"]
                            or any(name in entry and not isinstance(entry[name], list) for name in ("models", "quest_refs"))
                        ):
                            continue
                        if quest_ref is not None and "quest_refs" in entry and quest_ref not in entry["quest_refs"]:
                            continue
                        api_key_env = entry.get("api_key_env")
                        key = os.environ.get(api_key_env) if isinstance(api_key_env, str) else None
                        if not isinstance(key, str) or not key or any(ord(c) < 32 or ord(c) > 126 for c in key):
                            continue
                        for endpoint in entry["endpoints"]:
                            if not isinstance(endpoint, str):
                                continue
                            try:
                                validate_content_endpoint(endpoint)
                                return True
                            except ValueError:
                                continue
            except (OSError, ValueError):
                pass
        return False

    def unavailable_reason(context):
        if context.root_kind == "target":
            quest_ref = None
            try:
                scope = agent_runtime.verify_root_agent_runtime_scope(
                    root_kind=context.root_kind,
                    run_ref=context.run_ref,
                    attempt_ref=context.attempt_ref,
                    root_session_ref=context.root_session_ref,
                    fence_ref=context.fence_ref,
                    runtime_binding_hash=context.capability_binding_hash,
                )
                quest_ref = scope.get("quest_ref") if isinstance(scope, dict) else None
            except Exception:
                quest_ref = None
            if not (
                (credentials is not None and credentials.has_any_credentials(quest_ref=quest_ref))
                or _has_usable_env_config(quest_ref)
            ):
                return "writing_model_unconfigured"
        if context.root_kind == "companion":
            if human_collaboration is None:
                return "writing_model_unconfigured"
            bound = human_collaboration.query_companion_writing_model(context.run_ref)
            if bound is None:
                return "writing_model_unconfigured"
            try:
                if ContentModel.model_validate(bound).kind == "current":
                    return "writing_model_unconfigured"
            except ValidationError:
                return "writing_model_unconfigured"
        return None

    return SemanticOperation(
        semantic_operation_id="assistant.content.generate",
        owning_module="agent_runtime",
        access_mode="read",
        external_billable=True,
        unavailable_reason=unavailable_reason,
        description=(
            "安全转发用户选择的外部写作模型请求（支持 OpenAI Chat Completions、OpenAI Responses 与 Anthropic Messages，"
            "自动跳过 Anthropic thinking/redacted_thinking 块）。系统不做输入超窗自动精简重试，也不把截断残文当作正文返回；"
            "失败返回平铺 ErrorEnvelope({code, owner, effect_status, path, message})：遇 context_overflow 或三协议 output_truncated "
            "由调用方自主拆段或续写；遇 effect_status='unknown' 时发前记账阻止盲重发，核实远端记录与草稿确认未生效后可传 "
            "verified_unresolved_call_ref 解阻重发。"
        ),
        input_schema={
            "type": "object",
            "properties": {
                "config_ref": {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,64}$"},
                "model": {
                    "type": "object",
                    "properties": {
                        "kind": {"type": "string", "enum": ["task_api"]},
                        "endpoint": {"type": "string", "maxLength": 2048},
                        "model": {"type": "string", "minLength": 1, "maxLength": 256},
                        "protocol": {
                            "type": "string",
                            "enum": ["openai_chat_completions", "openai_responses", "anthropic_messages"],
                        },
                        "api_key_ref": {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,64}$"},
                        "instructions": {"type": ["string", "null"], "maxLength": 12000},
                    },
                    "required": ["kind", "endpoint", "model", "protocol", "api_key_ref"],
                    "additionalProperties": False,
                },
                "messages": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 100,
                    "items": {
                        "type": "object",
                        "properties": {
                            "role": {"type": "string", "enum": ["system", "user", "assistant"]},
                            "content": {"type": "string", "maxLength": 1000000},
                        },
                        "required": ["role", "content"],
                        "additionalProperties": False,
                    },
                },
                "verified_unresolved_call_ref": {
                    "type": "string",
                    "pattern": "^extcall_[a-f0-9]{24}$",
                    "description": "Explicitly unblock a prior unknown billable call after verifying provider billing and draft state.",
                },
            },
            "required": ["messages"],
            "additionalProperties": False,
        },
        output_schema={"type": "object"},
        handler=call,
    )
