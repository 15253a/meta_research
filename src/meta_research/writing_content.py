"""Invoke the selected text protocol. Companion owns research and file delivery."""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from pydantic import ValidationError

from meta_research.companion_writing import ContentModel, validate_content_endpoint
from meta_research.owners.common import canonical_hash


class ContentModelError(ValueError):
    """Stable failure code with diagnostics safe to return to the caller."""

    def __init__(self, reason_code: str, category: str, message: str, correction: str,
                 **context: object) -> None:
        super().__init__("content_model_call_failed")
        self.details = {"reason_code": reason_code, "category": category,
                        "message": message, "correction": correction, **context}


class _OutputTruncatedError(Exception):
    """Provider hit its max output token limit; partial text must not be returned as prose."""

    def __init__(self, protocol: str) -> None:
        super().__init__(protocol)
        self.protocol = protocol


class WritingBillableCallLedger:
    """Minimal pre-send durable ledger preventing blind re-dispatch across retries/restarts."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._path), timeout=5.0, isolation_level=None)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("PRAGMA busy_timeout=5000")
        except BaseException:
            conn.close()
            raise
        return conn

    def _ensure_schema(self) -> None:
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            conn = self._connect()
            try:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS writing_billable_calls ("
                    "call_ref TEXT PRIMARY KEY, "
                    "scope_ref TEXT NOT NULL, "
                    "target_key TEXT NOT NULL, "
                    "request_hash TEXT NOT NULL, "
                    "state TEXT NOT NULL CHECK (state IN ('in_flight', 'completed', 'completed_error', 'unknown', 'not_sent')), "
                    "created_at REAL NOT NULL, "
                    "updated_at REAL NOT NULL)"
                )
                conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_writing_billable_unresolved "
                    "ON writing_billable_calls(scope_ref, target_key, request_hash) "
                    "WHERE state IN ('in_flight', 'unknown')"
                )
            finally:
                conn.close()

    def begin_call(
        self,
        *,
        scope_ref: str,
        target_key: str,
        request_hash: str,
    ) -> tuple[bool, str]:
        now = time.time()
        call_ref = "writecall_" + secrets.token_hex(12)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(
                    "SELECT call_ref FROM writing_billable_calls "
                    "WHERE scope_ref = ? AND target_key = ? AND request_hash = ? "
                    "AND state IN ('in_flight', 'unknown') LIMIT 1",
                    (scope_ref, target_key, request_hash),
                ).fetchone()
                if existing is not None:
                    conn.execute("ROLLBACK")
                    return False, str(existing[0])
                conn.execute(
                    "INSERT INTO writing_billable_calls "
                    "(call_ref, scope_ref, target_key, request_hash, state, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, 'in_flight', ?, ?)",
                    (call_ref, scope_ref, target_key, request_hash, now, now),
                )
                conn.execute("COMMIT")
                return True, call_ref
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                conn.close()

    def finish_call(self, call_ref: str, state: str) -> None:
        if state not in {"completed", "completed_error", "unknown", "not_sent"}:
            raise ValueError(f"invalid_billable_call_state:{state}")
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "UPDATE writing_billable_calls SET state = ?, updated_at = ? "
                    "WHERE call_ref = ?",
                    (state, now, call_ref),
                )
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                conn.close()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        # A configured endpoint never delegates its credential to another URL.
        return None


def _open_content_model(request, *, timeout):
    return urllib.request.build_opener(_NoRedirect()).open(request, timeout=timeout)


def _configuration(selection, env, credentials, quest_ref):
    if isinstance(selection, str):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", selection):
            raise ValueError("content_model_configuration_invalid")
        try:
            config = json.loads(Path(env["META_RESEARCH_CONTENT_MODELS"]).read_text(encoding="utf-8"))[selection]
            endpoint, model = config["endpoint"], config["model"]
            validate_content_endpoint(endpoint)
            key = env[config["api_key_env"]]
            protocol = config.get("protocol", "openai_chat_completions")
            if protocol not in {"openai_chat_completions", "openai_responses", "anthropic_messages"}:
                raise ValueError()
            if (not isinstance(model, str) or not model.strip() or not isinstance(key, str) or not key
                    or any(ord(c) < 32 or ord(c) > 126 for c in key)
                    or (config.get("instructions") is not None and not isinstance(config["instructions"], str))):
                raise ValueError()
            return endpoint, model, protocol, key, config.get("instructions")
        except (KeyError, OSError, TypeError, ValueError):
            raise ValueError("content_model_configuration_unavailable") from None
    try:
        selected = ContentModel.model_validate(selection)
    except ValueError:
        raise ValueError("content_model_configuration_invalid") from None
    if selected.kind != "task_api":
        raise ValueError("content_model_configuration_invalid")
    key = None if credentials is None else credentials.resolve(selected.api_key_ref,
        quest_ref=quest_ref, endpoint=selected.endpoint, model=selected.model)
    if key is None:
        try:
            entry = json.loads(Path(env["META_RESEARCH_CONTENT_CREDENTIALS"]).read_text(encoding="utf-8"))[selected.api_key_ref]
        except (KeyError, OSError, TypeError, ValueError):
            raise ValueError("content_model_credential_unavailable") from None
        if (not isinstance(entry, dict) or not isinstance(entry.get("endpoints"), list)
                or selected.endpoint not in entry["endpoints"]
                or any(name in entry and not isinstance(entry[name], list) for name in ("models", "quest_refs"))
                or ("models" in entry and selected.model not in entry["models"])
                or ("quest_refs" in entry and quest_ref not in entry["quest_refs"])):
            raise ValueError("content_model_credential_scope_denied")
        try:
            key = env[entry["api_key_env"]]
        except (KeyError, TypeError):
            raise ValueError("content_model_credential_unavailable") from None
    if not isinstance(key, str) or not key or any(ord(c) < 32 or ord(c) > 126 for c in key):
        raise ValueError("content_model_credential_unavailable")
    return selected.endpoint, selected.model, selected.protocol, key, selected.instructions


_CONTEXT_OVERFLOW_CODES = frozenset({
    "context_length_exceeded",
    "string_above_max_length",
})
_CONTEXT_OVERFLOW_PHRASES = (
    "context_length_exceeded",
    "maximum context length",
    "context window",
    "prompt is too long",
    "input length and max_tokens exceed",
    "exceeds the context",
    "too many tokens",
    "request too large",
)


def _is_context_overflow_http_error(status_code: int, raw_body: bytes) -> bool:
    if status_code == 413:
        return True
    if status_code not in {400, 422} or not raw_body:
        return False
    text_body = raw_body.decode("utf-8", errors="replace")
    candidates: list[str] = []
    try:
        parsed = json.loads(text_body)
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        err = parsed.get("error")
        if isinstance(err, dict):
            code = err.get("code")
            if isinstance(code, str) and code.strip().lower() in _CONTEXT_OVERFLOW_CODES:
                return True
            for k in ("code", "type", "message"):
                v = err.get(k)
                if isinstance(v, str):
                    candidates.append(v.lower())
        for k in ("code", "type", "message"):
            v = parsed.get(k)
            if isinstance(v, str):
                candidates.append(v.lower())
    else:
        candidates.append(text_body.lower())
    return any(phrase in item for item in candidates for phrase in _CONTEXT_OVERFLOW_PHRASES)


def _response_text(value, protocol):
    if not isinstance(value, dict):
        raise ValueError()
    if protocol == "openai_chat_completions":
        choices = value.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ValueError()
        choice = choices[0]
        finish_reason = choice.get("finish_reason")
        if finish_reason == "length":
            raise _OutputTruncatedError(protocol)
        message = choice.get("message")
        if not isinstance(message, dict) or finish_reason not in {None, "stop"} or message.get("refusal"):
            raise ValueError()
        return message["content"]
    if protocol == "openai_responses":
        status = value.get("status")
        if status == "incomplete":
            incomplete_details = value.get("incomplete_details")
            if isinstance(incomplete_details, dict) and incomplete_details.get("reason") == "max_output_tokens":
                raise _OutputTruncatedError(protocol)
            raise ValueError()
        if status != "completed" or value.get("error"):
            raise ValueError()
        output = value.get("output")
        if not isinstance(output, list):
            raise ValueError()
        blocks = []
        for item in output:
            if not isinstance(item, dict):
                raise ValueError()
            if item.get("type") != "message":
                continue
            item_content = item.get("content")
            if not isinstance(item_content, list):
                raise ValueError()
            for block in item_content:
                if not isinstance(block, dict) or block.get("type") != "output_text" or not isinstance(block.get("text"), str):
                    raise ValueError()
                blocks.append(block["text"])
        return "\n".join(blocks)
    stop_reason = value.get("stop_reason")
    if stop_reason == "max_tokens":
        raise _OutputTruncatedError(protocol)
    if stop_reason != "end_turn":
        raise ValueError()
    content_blocks = value.get("content")
    if not isinstance(content_blocks, list):
        raise ValueError()
    texts = []
    for block in content_blocks:
        if not isinstance(block, dict):
            raise ValueError()
        block_type = block.get("type")
        if block_type in {"thinking", "redacted_thinking"}:
            continue
        if block_type != "text" or not isinstance(block.get("text"), str):
            raise ValueError()
        texts.append(block["text"])
    return "\n".join(texts)


def generate(config_ref: str | dict, request: dict, *, environment=None, opener=None,
             credentials=None, quest_ref=None, billable_ledger: WritingBillableCallLedger | None = None,
             scope_ref: str | None = None) -> str:
    env = os.environ if environment is None else environment
    opener = _open_content_model if opener is None else opener
    endpoint, model, protocol, key, instructions = _configuration(config_ref, env, credentials, quest_ref)
    messages = request.get("messages")
    if (set(request) != {"messages"} or not isinstance(messages, list) or not messages
            or any(not isinstance(item, dict) or set(item) != {"role", "content"}
                or item["role"] not in {"system", "user", "assistant"}
                or not isinstance(item["content"], str) for item in messages)):
        raise ValueError("content_model_request_invalid")
    messages = list(messages)
    if instructions:
        messages.insert(0, {"role": "system", "content": instructions})
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
    if protocol == "openai_responses":
        payload = {"model": model, "input": messages}
    elif protocol == "anthropic_messages":
        payload = {"model": model, "max_tokens": 8192,
            "messages": [item for item in messages if item["role"] != "system"]}
        system = "\n\n".join(item["content"] for item in messages if item["role"] == "system")
        if system:
            payload["system"] = system
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"}
    else:
        payload = {"model": model, "messages": messages}
    body = json.dumps(payload).encode("utf-8")
    if len(body) > 8 * 1024 * 1024:
        raise ValueError("content_model_request_too_large")
    call_ref: str | None = None
    if billable_ledger is not None:
        target_key = canonical_hash({"endpoint": endpoint, "model": model, "protocol": protocol})
        request_hash = canonical_hash({"payload": payload})
        reserved, existing_or_new = billable_ledger.begin_call(
            scope_ref=scope_ref or quest_ref or "global",
            target_key=target_key,
            request_hash=request_hash,
        )
        if not reserved:
            raise ContentModelError(
                "unknown_outcome_blocked",
                "temporary_unavailable",
                "An earlier billable content model call for this exact request has an unknown outcome; blind re-dispatch is blocked.",
                "Outcome unknown: check the remote service or adjust the request before making a new call; keep existing draft output.",
                outcome="unknown",
                call_ref=existing_or_new,
                effect_status="unknown",
                recovery_owner="system",
            )
        call_ref = existing_or_new
    call = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    try:
        with opener(call, timeout=180) as response:
            raw = response.read(8 * 1024 * 1024 + 1)
            remaining_len = getattr(response, "length", None)
            headers_obj = getattr(response, "headers", None)
            declared_len = headers_obj.get("Content-Length") if hasattr(headers_obj, "get") else None
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError()
        if isinstance(remaining_len, int) and remaining_len > 0:
            raise http.client.IncompleteRead(raw, remaining_len)
        if (
            isinstance(declared_len, str)
            and declared_len.strip().isdigit()
            and len(raw) < int(declared_len.strip())
        ):
            raise http.client.IncompleteRead(raw, int(declared_len.strip()) - len(raw))
        result = _response_text(json.loads(raw), protocol)
        if not isinstance(result, str) or not result.strip() or key in result:
            raise ValueError()
        if billable_ledger is not None and call_ref is not None:
            billable_ledger.finish_call(call_ref, "completed")
        return result
    except _OutputTruncatedError as truncated:
        if billable_ledger is not None and call_ref is not None:
            billable_ledger.finish_call(call_ref, "completed_error")
        raise ContentModelError(
            "output_truncated",
            "output_limit",
            "The selected provider truncated the response at its max output token limit; partial text was not returned.",
            "Split the writing task into smaller sections or continue explicitly from the Companion session; keep existing draft output.",
            protocol=truncated.protocol,
            recovery_owner="agent",
        ) from None
    except urllib.error.HTTPError as error:
        raw_error_body = b""
        try:
            raw_error_body = error.read(65536)
        except OSError:
            raw_error_body = b""
        finally:
            error.close()
        is_unknown_http = error.code in {408, 504}
        if billable_ledger is not None and call_ref is not None:
            billable_ledger.finish_call(call_ref, "unknown" if is_unknown_http else "completed_error")
        if error.code == 401:
            raise ContentModelError("authentication_failed", "authorization",
                "The provider rejected the configured credentials.",
                ("Use the Writing form's Save key action to replace the credential under the same reference, "
                 "then continue the original conversation; keep the draft and selected model."
                 if isinstance(config_ref, dict) else
                 "Ask the configuration owner to repair credentials; keep the draft and selected model."),
                http_status=error.code) from None
        if error.code == 403:
            reason, category, message, correction = ("authorization_denied", "authorization",
                "The selected provider denied access to this model.",
                "Ask the configuration owner to restore model permission; keep the draft.")
        elif error.code == 429:
            reason, category, message, correction = ("rate_limited", "temporary_unavailable",
                "The provider's rate or quota limit was reached.",
                "Check rate/quota limits before another call; keep the draft and selected model.")
        elif is_unknown_http:
            extra_unknown: dict[str, object] = {
                "http_status": error.code,
                "outcome": "unknown",
                "effect_status": "unknown",
                "recovery_owner": "system",
            }
            if call_ref is not None:
                extra_unknown["call_ref"] = call_ref
            raise ContentModelError(
                "timeout",
                "temporary_unavailable",
                "The selected provider or its gateway timed out.",
                "Outcome unknown: check the service before another call; keep existing output and model choice.",
                **extra_unknown,
            ) from None
        elif error.code >= 500:
            reason, category, message, correction = ("service_unavailable", "temporary_unavailable",
                "The selected provider returned a server failure.",
                "Check the selected service's availability before another call; retain the draft and selected model.")
        elif 300 <= error.code < 400:
            reason, category, message, correction = ("endpoint_redirect_rejected", "tool_contract",
                "The configured endpoint redirected the request; credentials were not forwarded.",
                "Ask the configuration owner to verify the exact endpoint; do not send credentials to the redirect location.")
        elif error.code in {404, 405, 410, 415}:
            reason, category, message, correction = ("configuration_rejected", "tool_contract",
                "The endpoint, model, method or media type was rejected.",
                "Ask the configuration owner to fix the selected endpoint/model contract; changing messages cannot fix it.")
        elif _is_context_overflow_http_error(error.code, raw_error_body):
            raise ContentModelError(
                "context_overflow",
                "submission",
                "The submitted messages exceeded the selected model's input context window.",
                "Condense or split the submitted messages into smaller sections from the Companion session before calling again; the system does not auto-trim prompts.",
                http_status=error.code,
                recovery_owner="agent",
            ) from None
        elif error.code in {400, 413, 422}:
            reason, category, message, correction = ("request_rejected", "submission",
                "The selected provider rejected the content request.",
                "Check the submitted messages and the selected model's supported request contract; preserve the scientific evidence.")
        else:
            reason, category, message, correction = ("request_rejected", "provider_rejection",
                "The provider rejected the call; its HTTP status does not establish a repairable submission error.",
                "Check the selected provider's documented status and configuration before deciding whether the submission can be corrected; preserve the current draft.")
        raise ContentModelError(reason, category, message, correction, http_status=error.code) from None
    except (urllib.error.URLError, OSError, http.client.HTTPException) as error:
        if billable_ledger is not None and call_ref is not None:
            billable_ledger.finish_call(call_ref, "unknown")
        timed_out = isinstance(error, TimeoutError) or isinstance(getattr(error, "reason", None), TimeoutError)
        extra_net: dict[str, object] = {
            "outcome": "unknown",
            "effect_status": "unknown",
            "recovery_owner": "system",
        }
        if call_ref is not None:
            extra_net["call_ref"] = call_ref
        raise ContentModelError("timeout" if timed_out else "unreachable", "temporary_unavailable",
            "The selected provider timed out." if timed_out else "The selected provider connection failed.",
            "The remote generation outcome is unknown. Check the connection/service before another call; preserve existing draft output and model choice.",
            **extra_net) from None
    except ContentModelError:
        raise
    except (ValueError, KeyError, IndexError, TypeError):
        if billable_ledger is not None and call_ref is not None:
            billable_ledger.finish_call(call_ref, "completed_error")
        # Never include provider bodies, submitted messages or credentials.
        raise ContentModelError("invalid_response", "tool_contract",
            "The selected provider did not return complete, nonempty text in the selected protocol (including refusal or malformed response).",
            "Ask the configuration owner to check the selected endpoint's response contract; keep existing draft output.") from None




_PREFLIGHT_ERROR_DESCRIPTIONS: dict[str, str] = {
    "content_model_selection_mismatch": "The call does not match the user's original Writing selection. Keep the same model and task; do not substitute a model or credential. A new choice requires the user to start a Writing request with that choice.",
    "content_model_credential_unavailable": "No usable restricted credential is available. No provider call ran. Add or repair the credential through the Writing form or restricted environment, preserving task/model and draft.",
    "content_model_credential_scope_denied": "This credential does not authorize this Quest, exact endpoint or model. No provider call ran. Obtain an authorized reference for this selection; do not change destinations to bypass it.",
    "content_model_configuration_invalid": "config_ref must name the selected model using 1–64 letters, digits, underscores or hyphens; do not substitute another model.",
    "content_model_configuration_unavailable": "config_ref has no usable configuration; no provider call ran. Verify the reference or ask the configuration owner to restore META_RESEARCH_CONTENT_MODELS, endpoint/model and api_key_env; keep the draft.",
    "content_model_request_invalid": "messages must be nonempty, with only role (system/user/assistant) and text content. Correct the message shape, preserving evidence.",
    "content_model_request_too_large": "The model/messages JSON exceeds 8 MiB. Send smaller authorized excerpts or split the writing task; retain the draft and original evidence.",
}


def content_model_operation(agent_runtime, human_collaboration=None, credentials=None, *,
                            billable_ledger: WritingBillableCallLedger | None = None):
    """The daemon retains credentials; the native assistant receives only text."""
    from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation
    resolved_ledger = (
        billable_ledger
        if billable_ledger is not None
        else (
            WritingBillableCallLedger(credentials.root.parent / "writing-billable-calls.sqlite3")
            if credentials is not None and hasattr(credentials, "root")
            else None
        )
    )
    def call(context, arguments):
        scope = agent_runtime.verify_root_agent_runtime_scope(root_kind=context.root_kind,
            run_ref=context.run_ref, attempt_ref=context.attempt_ref,
            root_session_ref=context.root_session_ref, fence_ref=context.fence_ref,
            runtime_binding_hash=context.capability_binding_hash)
        try:
            if "config_ref" in arguments and "model" in arguments:
                raise ValueError("content_model_selection_mismatch")
            selection = arguments.get("model", arguments.get("config_ref"))
            bound = (human_collaboration.query_companion_writing_model(context.run_ref)
                if context.root_kind == "companion" and human_collaboration is not None else None)
            if bound is not None:
                chosen = ContentModel.model_validate(bound)
                if chosen.kind == "current":
                    raise ValueError("content_model_selection_mismatch")
                expected = chosen.config_ref if chosen.kind == "configured_api" else chosen.model_dump(exclude_none=True)
                if selection is not None:
                    actual = ContentModel.model_validate(selection).model_dump(exclude_none=True) if isinstance(selection, dict) else selection
                    if actual != expected:
                        raise ValueError("content_model_selection_mismatch")
                selection = expected
            if selection is None:
                raise ValueError("content_model_configuration_invalid")
            ledger_scope = (
                f"target:{scope.get('target_ref') or context.run_ref}"
                if context.root_kind == "target"
                else f"{context.root_kind}:{context.root_session_ref}"
            )
            result = generate(
                selection,
                {"messages": arguments["messages"]},
                credentials=credentials,
                quest_ref=scope.get("quest_ref"),
                billable_ledger=resolved_ledger,
                scope_ref=ledger_scope,
            )
        except ValidationError:
            code = "content_model_configuration_invalid"
            raise SemanticMcpError(
                code,
                {"reason_code": code, "correction": _PREFLIGHT_ERROR_DESCRIPTIONS[code]},
            ) from None
        except ValueError as error:
            code = str(error)
            details = getattr(error, "details", None)
            if details is None and code in _PREFLIGHT_ERROR_DESCRIPTIONS:
                details = {"reason_code": code, "correction": _PREFLIGHT_ERROR_DESCRIPTIONS[code]}
            raise SemanticMcpError(code, details) from None
        # Cancellation/recovery can rotate the fence while a provider responds.
        # Its external work may have happened; never deliver it under a stale task.
        agent_runtime.verify_root_agent_runtime_scope(root_kind=context.root_kind,
            run_ref=context.run_ref, attempt_ref=context.attempt_ref,
            root_session_ref=context.root_session_ref, fence_ref=context.fence_ref,
            runtime_binding_hash=context.capability_binding_hash)
        return {**({"config_ref": selection} if isinstance(selection, str) else {"model": selection}), "content": result}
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
                        except ValueError:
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

    return SemanticOperation(semantic_operation_id="assistant.content.generate",
        owning_module="agent_runtime", access_mode="read", external_billable=True,
        unavailable_reason=unavailable_reason,
        description="安全转发至用户选择的外部写作模型（付费外调，发前记账防跨重启盲重发；跳过 Anthropic thinking 块）。普通 Writing 只传 messages，沿本原生会话持久绑定的模型；研究内传 config_ref 或 task_api 的 model 对象。支持 OpenAI Chat Completions、Responses 和 Anthropic Messages 协议。系统不做输入超窗自动精简重试，精准区分 context_overflow（输入超窗）、output_truncated（三协议输出截断，绝不把残文当正文返回）、普通 HTTP 400（request_rejected）与超时/未知（effect_status=unknown，不盲重发）；超窗或截断由 Companion 自主精简拆段或续写。文本仍须核对修订并落盘 deliverables/。",
        input_schema={"type": "object", "properties": {
            "config_ref": {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,64}$"},
            "model": {"type": "object", "properties": {
                "kind": {"type": "string", "enum": ["task_api"]},
                "endpoint": {"type": "string", "maxLength": 2048},
                "model": {"type": "string", "minLength": 1, "maxLength": 256},
                "protocol": {"type": "string", "enum": ["openai_chat_completions", "openai_responses", "anthropic_messages"]},
                "api_key_ref": {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,64}$"},
                "instructions": {"type": ["string", "null"], "maxLength": 12000}},
                "required": ["kind", "endpoint", "model", "protocol", "api_key_ref"], "additionalProperties": False},
            "messages": {"type": "array", "minItems": 1, "maxItems": 100, "items": {
                "type": "object", "properties": {
                    "role": {"type": "string", "enum": ["system", "user", "assistant"]},
                    "content": {"type": "string", "maxLength": 1000000}},
                "required": ["role", "content"], "additionalProperties": False}}},
            "required": ["messages"], "additionalProperties": False},
        output_schema={"type": "object"}, handler=call,
        error_descriptions=_PREFLIGHT_ERROR_DESCRIPTIONS)
