"""Three-view whitelist sanitization, secret redaction, streaming scrubber, and authenticated value sealing."""

from __future__ import annotations

import base64
import codecs
import hashlib
import hmac
import math
import re
import secrets
import traceback
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

REDACTED = "[redacted]"

_SENSITIVE_KEYS = frozenset(
    {
        "authorization",
        "proxy_authorization",
        "authorization_header",
        "cookie",
        "cookies",
        "set_cookie",
        "session_cookie",
        "sessionid",
        "sid",
        "password",
        "passwd",
        "passphrase",
        "otp",
        "one_time_password",
        "secret",
        "client_secret",
        "token",
        "access_token",
        "refresh_token",
        "session_token",
        "id_token",
        "auth_token",
        "api_token",
        "bootstrap_token",
        "csrf_token",
        "bearer_token",
        "personal_access_token",
        "api_key",
        "apikey",
        "x_api_key",
        "secret_key",
        "access_key",
        "secret_access_key",
        "private_key",
        "ssh_private_key",
        "subscription_key",
        "ocp_apim_subscription_key",
        "credential",
        "credentials",
        "bearer",
    }
)

_SENSITIVE_KEY_SUFFIXES = (
    "_password",
    "_passphrase",
    "_secret",
    "_token",
    "_api_key",
    "_apikey",
    "_secret_key",
    "_access_key",
    "_private_key",
    "_subscription_key",
    "_auth_key",
    "_signing_key",
    "_encryption_key",
    "_credential",
    "_credentials",
    "_cookie",
    "_cookies",
    "_authorization",
    "_auth",
)

_SENSITIVE_URL_QUERY_NAMES = frozenset(
    {
        "access_token",
        "api_key",
        "api-key",
        "apikey",
        "auth",
        "authorization",
        "cookie",
        "expires",
        "googleaccessid",
        "key",
        "password",
        "se",
        "secret",
        "session",
        "sessionid",
        "set-cookie",
        "sig",
        "signature",
        "sid",
        "ske",
        "skoid",
        "sks",
        "skt",
        "sktid",
        "skv",
        "sp",
        "spr",
        "srt",
        "ss",
        "st",
        "subscription-key",
        "subscription_key",
        "sv",
        "token",
    }
)

_REQUEST_ID_KEYS = frozenset(
    {
        "request_id",
        "requestid",
        "x_request_id",
        "trace_id",
        "traceid",
        "correlation_id",
        "cf_ray",
    }
)

# Explicit whitelist of structural keys kept by sanitize_native_error().
# Arbitrary blobs (`raw`, `headers`, `body`, `payload`, credentials, etc.) are dropped.
_NATIVE_ERROR_SAFE_KEYS = frozenset(
    {
        "type",
        "code",
        "error_code",
        "native_code",
        "status",
        "status_code",
        "http_status",
        "http_status_code",
        "detail_kind",
        "message",
        "reason",
        "category",
        "classification",
        "retryable",
        "retry_after",
        "will_retry",
        "provider",
        "source",
        "stage",
        "exit_code",
        "signal",
        "termination_reason",
        "operation_id",
        "thread_id",
        "turn_id",
        "param",
        "error",
        "codex_error_info",
        "additional_details",
        # Request ID keys are conditionally allowed when strip_request_ids=False
        "request_id",
        "x_request_id",
        "trace_id",
        "correlation_id",
        "cf_ray",
    }
)

_SENSITIVE_CLI_FLAGS = frozenset(
    {
        "-k",
        "-h",
        "--header",
        "--api-key",
        "--apikey",
        "--token",
        "--access-token",
        "--auth-token",
        "--bearer",
        "--secret",
        "--client-secret",
        "--password",
        "--passwd",
        "--passphrase",
        "--auth",
        "--authorization",
        "--cookie",
        "--subscription-key",
        "--key",
    }
)

_CAMEL_RE_1 = re.compile(r"([a-z0-9])([A-Z])")
_CAMEL_RE_2 = re.compile(r"([A-Z]+)([A-Z][a-z])")

_PEM_BEGIN_RE = re.compile(r"-----BEGIN(?: [A-Z0-9]{1,32})? PRIVATE KEY-----", re.IGNORECASE)
_PEM_END_RE = re.compile(r"-----END(?: [A-Z0-9]{1,32})? PRIVATE KEY-----", re.IGNORECASE)

_HEADER_LINE_RE = re.compile(
    r"(?im)(\b(?:authorization|proxy-authorization|set-cookie|cookie|x-api-key|x-auth-token|ocp-apim-subscription-key)\s*:\s*)([^\r\n]+)"
)

_BEARER_RE = re.compile(r"(?i)(\b(?:bearer|basic)\s+)(\[redacted\]|[^\s,;\"'<>]+)")

_ASSIGNMENT_RE = re.compile(
    r"(?ix)"
    r"(\b(?:password|passwd|passphrase|set[\s_-]*cookie|cookie|sessionid|sid|"
    r"authorization|x[\s_-]*api[\s_-]*key|subscription[\s_-]*key|otp|one[\s_-]*time[\s_-]*password|"
    r"client[\s_-]*secret|private[\s_-]*key|api[\s_-]*(?:key|token)|"
    r"access[\s_-]*(?:key|token)|refresh[\s_-]*token|session[\s_-]*token|"
    r"id[\s_-]*token|auth[\s_-]*token|bootstrap[\s_-]*token|csrf[\s_-]*token|"
    r"personal[\s_-]*access[\s_-]*token|secret[\s_-]*key|secret|token|credential(?:s)?)"
    r"[\"']?\s*[:=]\s*[\"']?)"
    r"(\[redacted\]|[^\s&;,\"'<>}\]]+)"
)

_KNOWN_TOKEN_RE = re.compile(
    r"(?:"
    r"github_pat_[A-Za-z0-9_]{12,}|"
    r"gh[pousr]_[A-Za-z0-9_]{12,}|"
    r"xox[baprs]-[A-Za-z0-9-]{12,}|"
    r"sk-[A-Za-z0-9_-]{16,}|"
    r"AKIA[A-Z0-9]{16}|"
    r"AIza[0-9A-Za-z_-]{20,}|"
    r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r")"
)

_URL_RE = re.compile(r"\b[a-z][a-z0-9+.-]{0,15}://[^\s<>'\"}\]]+", re.IGNORECASE)

_SEAL_PREFIX = "sealed:v1:"


def _normalize_key(key: str) -> str:
    spaced = _CAMEL_RE_2.sub(r"\1_\2", _CAMEL_RE_1.sub(r"\1_\2", key.strip()))
    return re.sub(r"[^a-z0-9]+", "_", spaced.lower()).strip("_")


def is_sensitive_key(key: str) -> bool:
    """Return True if a mapping/header/env key name denotes a secret or credential."""
    normalized = _normalize_key(key)
    return normalized in _SENSITIVE_KEYS or normalized.endswith(_SENSITIVE_KEY_SUFFIXES)


def _redact_pem_blocks(text: str) -> str:
    """Linear-time O(N) PEM private-key scrubber (immune to repeated-header ReDoS)."""
    if "-----" not in text:
        return text
    out: list[str] = []
    pos = 0
    length = len(text)
    while pos < length:
        begin = _PEM_BEGIN_RE.search(text, pos)
        if begin is None:
            out.append(text[pos:])
            break
        out.append(text[pos : begin.start()])
        out.append(REDACTED)
        end = _PEM_END_RE.search(text, begin.end())
        if end is None:
            # Unterminated private-key block: scrub to end of current line so later lines still scan cleanly.
            nl = text.find("\n", begin.end())
            if nl == -1:
                pos = length
            else:
                pos = nl
        else:
            pos = end.end()
    return "".join(out)


def _redact_url(match: re.Match[str]) -> str:
    raw = match.group(0)
    stripped = raw.rstrip(".,;!?)")
    trailing = raw[len(stripped) :]
    raw = stripped
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return REDACTED + trailing
    changed = False
    netloc = parsed.netloc
    if parsed.username is not None or parsed.password is not None:
        host = parsed.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port = f":{parsed.port}" if parsed.port is not None else ""
        netloc = f"{REDACTED}@{host}{port}"
        changed = True
    query = parsed.query
    if query:
        pairs = parse_qsl(query, keep_blank_values=True)
        redacted_pairs: list[tuple[str, str]] = []
        for name, val in pairs:
            cf = name.casefold()
            if (
                cf in _SENSITIVE_URL_QUERY_NAMES
                or is_sensitive_key(name)
                or cf.startswith(("x-amz-", "x-goog-"))
            ):
                redacted_pairs.append((name, REDACTED))
                changed = True
            else:
                redacted_pairs.append((name, val))
        if changed:
            query = urlencode(redacted_pairs)
    if not changed:
        return match.group(0)
    return urlunsplit((parsed.scheme, netloc, parsed.path, query, parsed.fragment)) + trailing


def _sub_header(match: re.Match[str]) -> str:
    if match.group(2).strip() == REDACTED:
        return match.group(0)
    return f"{match.group(1)}{REDACTED}"


def _sub_bearer(match: re.Match[str]) -> str:
    if match.group(2) == REDACTED:
        return match.group(0)
    return f"{match.group(1)}{REDACTED}"


def _sub_assignment(match: re.Match[str]) -> str:
    if match.group(2) == REDACTED:
        return match.group(0)
    return f"{match.group(1)}{REDACTED}"


def redact_text(value: str, *, extra_secrets: Sequence[str] = ()) -> str:
    """Idempotently scrub tokens, auth headers, cookies, private keys, and URL credentials."""
    if not value:
        return value
    text = value
    for secret in extra_secrets:
        if secret and len(secret) >= 4:
            text = text.replace(secret, REDACTED)
    if "-----" in text:
        text = _redact_pem_blocks(text)
    if "://" in text:
        text = _URL_RE.sub(_redact_url, text)
    if ":" in text:
        text = _HEADER_LINE_RE.sub(_sub_header, text)
    text = _BEARER_RE.sub(_sub_bearer, text)
    if ":" in text or "=" in text:
        text = _ASSIGNMENT_RE.sub(_sub_assignment, text)
    text = _KNOWN_TOKEN_RE.sub(REDACTED, text)
    return text


def redact_bytes(data: bytes, *, extra_secrets: Sequence[bytes] = ()) -> bytes:
    """Scrub secrets from UTF-8 text bytes (e.g. provider stderr logs)."""
    if not data:
        return data
    decoded = data.decode("utf-8", errors="replace")
    extra_strs = tuple(
        item.decode("utf-8", errors="ignore")
        for item in extra_secrets
        if item
    )
    redacted = redact_text(decoded, extra_secrets=extra_strs)
    return redacted.encode("utf-8")


class StreamRedactor:
    """Stateful streaming UTF-8 scrubber preserving boundary overlap and multiline PEM state."""

    def __init__(
        self,
        *,
        extra_secrets: Sequence[bytes | str] = (),
        flush_threshold: int = 32 * 1024,
    ) -> None:
        strs: list[str] = []
        for item in extra_secrets:
            if isinstance(item, bytes):
                decoded = item.decode("utf-8", errors="ignore")
            elif isinstance(item, str):
                decoded = item
            else:
                continue
            if len(decoded) >= 4:
                strs.append(decoded)
        self._extra_secrets = tuple(sorted(set(strs), key=len, reverse=True))
        max_secret = max((len(s) for s in self._extra_secrets), default=0)
        self._overlap = max(256, max_secret + 64)
        self._flush_threshold = max(self._overlap * 2, int(flush_threshold))
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._buf = ""
        self._in_pem = False

    def _scrub_segment(self, text: str) -> str:
        """Process text respecting multiline PEM private-key blocks across chunks."""
        if not text:
            return ""
        out: list[str] = []
        pos = 0
        length = len(text)
        while pos < length:
            if self._in_pem:
                end = _PEM_END_RE.search(text, pos)
                if end is None:
                    # Still inside multiline private key block — drop body completely.
                    return "".join(out)
                self._in_pem = False
                pos = end.end()
                continue
            begin = _PEM_BEGIN_RE.search(text, pos)
            if begin is None:
                out.append(redact_text(text[pos:], extra_secrets=self._extra_secrets))
                break
            if begin.start() > pos:
                out.append(redact_text(text[pos : begin.start()], extra_secrets=self._extra_secrets))
            out.append(REDACTED)
            end = _PEM_END_RE.search(text, begin.end())
            if end is None:
                self._in_pem = True
                break
            pos = end.end()
        return "".join(out)

    def feed(self, chunk: bytes) -> bytes:
        if not chunk:
            return b""
        self._buf += self._decoder.decode(chunk, final=False)
        out_parts: list[str] = []
        if "\n" in self._buf:
            cut = self._buf.rfind("\n") + 1
            out_parts.append(self._scrub_segment(self._buf[:cut]))
            self._buf = self._buf[cut:]
        if len(self._buf) >= self._flush_threshold:
            if self._in_pem:
                # Inside an active PEM block: retain only enough tail to detect END marker.
                tail = self._buf[-128:]
                self._buf = tail
            else:
                # Redact full buffer first so secrets spanning the boundary are caught,
                # then keep overlap tail for any secret starting near the end.
                redacted = self._scrub_segment(self._buf)
                if self._in_pem:
                    out_parts.append(redacted)
                    self._buf = ""
                elif len(redacted) > self._overlap:
                    emit_end = len(redacted) - self._overlap
                    out_parts.append(redacted[:emit_end])
                    self._buf = redacted[emit_end:]
                else:
                    self._buf = redacted
        return "".join(out_parts).encode("utf-8")

    def flush(self) -> bytes:
        self._buf += self._decoder.decode(b"", final=True)
        if not self._buf:
            return b""
        redacted = self._scrub_segment(self._buf)
        self._buf = ""
        return redacted.encode("utf-8")


def redact_cli_arguments(arguments: Sequence[str]) -> list[str]:
    """Redact credential-bearing CLI flags and embedded secrets in stdio argument lists."""
    redacted: list[str] = []
    redact_next = False
    for raw in arguments:
        if redact_next:
            redacted.append(REDACTED)
            redact_next = False
            continue
        lower = raw.lower()
        if lower in _SENSITIVE_CLI_FLAGS or (
            lower.startswith("--") and is_sensitive_key(lower[2:])
        ):
            redacted.append(raw)
            redact_next = True
            continue
        if "=" in raw and raw.startswith("-"):
            flag, _eq, val = raw.partition("=")
            flag_l = flag.lower()
            if flag_l in _SENSITIVE_CLI_FLAGS or (
                flag_l.startswith("--") and is_sensitive_key(flag_l[2:])
            ):
                redacted.append(f"{flag}={REDACTED}")
                continue
        redacted.append(redact_text(raw))
    return redacted


def redact_value(
    value: Any,
    *,
    depth: int = 0,
    max_depth: int = 6,
    extra_secrets: Sequence[str] = (),
) -> Any:
    """Recursively redact secrets and non-JSON values while preserving clean structure."""
    if depth > max_depth:
        return "<truncated>"
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return redact_text(value, extra_secrets=extra_secrets)
    if isinstance(value, BaseException):
        return f"<{type(value).__name__}>"
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, (str, int, float, bool)):
                continue
            key_str = str(key)
            if is_sensitive_key(key_str):
                result[key_str] = REDACTED
            else:
                result[key_str] = redact_value(
                    item,
                    depth=depth + 1,
                    max_depth=max_depth,
                    extra_secrets=extra_secrets,
                )
        return result
    if isinstance(value, (list, tuple, set, frozenset)):
        return [
            redact_value(
                item,
                depth=depth + 1,
                max_depth=max_depth,
                extra_secrets=extra_secrets,
            )
            for item in value
        ]
    return f"<{type(value).__name__}>"


def sanitize_native_error(
    native_error: object,
    *,
    strip_request_ids: bool = False,
) -> dict[str, Any] | None:
    """Whitelist-sanitize a provider native_error payload for persistence or fingerprinting.

    Keeps only structural diagnostic fields consumed downstream (dropping unwhitelisted
    blobs like ``raw``, ``headers``, ``body``, ``payload`` and any credential keys).
    When ``strip_request_ids=True``, omits dynamic request/trace IDs so rotating IDs
    never reset repeated-error detection.
    """
    if not isinstance(native_error, Mapping):
        return None
    return _sanitize_native_mapping(native_error, depth=0, strip_request_ids=strip_request_ids)


def _sanitize_native_mapping(
    mapping: Mapping[Any, Any],
    *,
    depth: int,
    strip_request_ids: bool,
) -> dict[str, Any]:
    if depth > 4:
        return {}
    out: dict[str, Any] = {}
    for key, val in mapping.items():
        if not isinstance(key, str):
            continue
        norm = _normalize_key(key)
        if strip_request_ids and norm in _REQUEST_ID_KEYS:
            continue
        if is_sensitive_key(key):
            continue
        if norm not in _NATIVE_ERROR_SAFE_KEYS:
            continue
        if isinstance(val, Mapping):
            nested = _sanitize_native_mapping(
                val, depth=depth + 1, strip_request_ids=strip_request_ids
            )
            if nested:
                out[key] = nested
        elif isinstance(val, (list, tuple)):
            out[key] = [
                _sanitize_native_mapping(item, depth=depth + 1, strip_request_ids=strip_request_ids)
                if isinstance(item, Mapping)
                else redact_value(item, depth=depth + 1)
                for item in val
            ]
        else:
            out[key] = redact_value(val, depth=depth + 1)
    return out


def sanitize_traceback_frames(
    error: BaseException | None,
    *,
    max_frames: int = 12,
) -> list[dict[str, Any]]:
    """Extract only whitelisted traceback locations (no source lines, locals, or message)."""
    if error is None or error.__traceback__ is None:
        return []
    frames = traceback.extract_tb(error.__traceback__)
    selected = frames[-max_frames:] if len(frames) > max_frames else frames
    return [
        {
            "file": frame.filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1],
            "line": frame.lineno,
            "function": frame.name,
        }
        for frame in selected
    ]


def format_field_path(path: str | Sequence[str | int] | None) -> str | None:
    """Format a field path as canonical ``a[0].b`` with no ``$.`` prefix, or None."""
    if path is None:
        return None
    if isinstance(path, str):
        cleaned = path.strip()
        if cleaned.startswith("$."):
            cleaned = cleaned[2:]
        elif cleaned == "$":
            cleaned = ""
        return cleaned or None
    parts: list[str] = []
    for item in path:
        if isinstance(item, int) and not isinstance(item, bool):
            if parts:
                parts[-1] = f"{parts[-1]}[{item}]"
            else:
                parts.append(f"[{item}]")
        elif isinstance(item, str) and item:
            segment = item[2:] if (not parts and item.startswith("$.")) else item
            if segment and segment != "$":
                parts.append(segment)
    return ".".join(parts) if parts else None


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    blocks = bytearray()
    counter = 0
    while len(blocks) < length:
        block = hmac.new(
            key,
            b"mr-seal-v1:" + nonce + counter.to_bytes(4, "big"),
            hashlib.sha256,
        ).digest()
        blocks.extend(block)
        counter += 1
    return bytes(blocks[:length])


def seal_secret_text(key: bytes, plaintext: str) -> str:
    """Unconditionally encrypt-then-MAC plaintext with the runtime transport key."""
    nonce = secrets.token_bytes(16)
    raw = plaintext.encode("utf-8")
    stream = _keystream(key, nonce, len(raw))
    ciphertext = bytes(a ^ b for a, b in zip(raw, stream))
    mac = hmac.new(key, b"mr-seal-mac-v1:" + nonce + ciphertext, hashlib.sha256).digest()
    return (
        _SEAL_PREFIX
        + base64.urlsafe_b64encode(nonce).decode("ascii")
        + ":"
        + base64.urlsafe_b64encode(ciphertext).decode("ascii")
        + ":"
        + base64.urlsafe_b64encode(mac).decode("ascii")
    )


def unseal_secret_text(key: bytes, value: str) -> str:
    """Decrypt a value produced by ``seal_secret_text``; pass unsealed strings through."""
    if not value.startswith(_SEAL_PREFIX):
        return value
    parts = value[len(_SEAL_PREFIX) :].split(":")
    if len(parts) != 3:
        raise ValueError("sealed_secret_malformed")
    nonce = base64.urlsafe_b64decode(parts[0].encode("ascii"))
    ciphertext = base64.urlsafe_b64decode(parts[1].encode("ascii"))
    mac = base64.urlsafe_b64decode(parts[2].encode("ascii"))
    expected = hmac.new(key, b"mr-seal-mac-v1:" + nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, expected):
        raise ValueError("sealed_secret_tampered")
    stream = _keystream(key, nonce, len(ciphertext))
    return bytes(a ^ b for a, b in zip(ciphertext, stream)).decode("utf-8")


__all__ = [
    "REDACTED",
    "StreamRedactor",
    "format_field_path",
    "is_sensitive_key",
    "redact_bytes",
    "redact_cli_arguments",
    "redact_text",
    "redact_value",
    "sanitize_native_error",
    "sanitize_traceback_frames",
    "seal_secret_text",
    "unseal_secret_text",
]
