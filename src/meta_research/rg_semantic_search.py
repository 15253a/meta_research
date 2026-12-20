"""Pure-Python semantic search, time-neutral relevance scoring, and compact prose formatting for RG."""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Iterable, Sequence

_QUOTED_RE = re.compile(r'"([^"]+)"')
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_QUERY_HEX_RE = re.compile(r"[0-9a-f]{12,}")
_EDGE_PUNCT = " \t\r\n,;:!?()[]{}<>\"'。，；：！？（）【】《》"

_EXCLUDED_KEYS = frozenset({
    "schema_ref",
    "receipt",
    "signature",
    "signature_chain",
    "idempotency_key",
    "query_revision",
    "origin_quest_ref",
    "quest_ref",
    "is_current",
    "selection_readers",
    "reader",
    "readers",
    "history_reader",
    "responses_reader",
    "deepfetch_reader",
    "treatments_reader",
    "asset_bindings",
    "selections",
})
_EXCLUDED_SUFFIXES = ("_hash", "_hashes", "_receipt", "_receipt_ref", "_receipt_hash", "_signature", "_at")

_HIGH_WEIGHT_KEYS = frozenset({
    "name",
    "title",
    "semantic_key",
    "method_key",
    "method_version",
    "version_label",
    "label",
    "role",
    "run_key",
    "attempt_key",
    "metric_name",
    "decision",
    "display_name",
    "record_ref",
    "disposition",
    "obligation",
    "purpose",
})
_MEDIUM_WEIGHT_KEYS = frozenset({
    "meaning",
    "description",
    "summary",
    "claim",
    "objective",
    "completion_criteria",
    "business_purpose",
    "processing",
    "source",
    "reading_summary",
    "note",
    "notes",
    "formal_rejection_code",
    "exploration_scope",
    "scope_and_constraints",
})


@dataclass(frozen=True)
class ParsedQuery:
    raw: str
    phrases: tuple[str, ...]
    tokens: tuple[str, ...]
    normalized_full: str
    allow_hex64: bool

    @property
    def terms(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(self.phrases + self.tokens))

    @property
    def is_empty(self) -> bool:
        return not self.phrases and not self.tokens


@dataclass(frozen=True)
class MatchScore:
    sort_key: tuple[int, int, int, int, int]
    matched_terms: frozenset[str]
    best_text: str


def _collapse(text: str) -> str:
    return " ".join(text.split())


def parse_query(query: str) -> ParsedQuery:
    raw = query.strip() if isinstance(query, str) else ""
    if not raw:
        return ParsedQuery(raw="", phrases=(), tokens=(), normalized_full="", allow_hex64=False)
    phrases: list[str] = []
    seen_phrases: set[str] = set()
    for match in _QUOTED_RE.finditer(raw):
        phrase = _collapse(match.group(1)).casefold()
        if phrase and phrase not in seen_phrases:
            seen_phrases.add(phrase)
            phrases.append(phrase)
    remainder = _QUOTED_RE.sub(" ", raw)
    tokens: list[str] = []
    seen_tokens: set[str] = set(seen_phrases)
    for part in remainder.split():
        cleaned = part.strip(_EDGE_PUNCT).casefold()
        if cleaned and cleaned not in seen_tokens:
            seen_tokens.add(cleaned)
            tokens.append(cleaned)
    full = _collapse(raw.replace('"', " ")).casefold()
    if not phrases and not tokens:
        # Preserve punctuation-only non-empty queries as a literal search term instead of treating them as empty.
        tokens.append(raw.casefold())
    allow_hex64 = bool(_QUERY_HEX_RE.search(full))
    return ParsedQuery(
        raw=raw,
        phrases=tuple(phrases),
        tokens=tuple(tokens),
        normalized_full=full,
        allow_hex64=allow_hex64,
    )


def _is_excluded_key(key: str) -> bool:
    low = key.casefold()
    return low in _EXCLUDED_KEYS or low.endswith(_EXCLUDED_SUFFIXES)


def _field_weight(key: str) -> int:
    low = key.casefold()
    if low in _HIGH_WEIGHT_KEYS:
        return 3
    if low in _MEDIUM_WEIGHT_KEYS:
        return 2
    return 1


def extract_semantic_fields(
    value: object,
    *,
    field_name: str = "",
    allow_hex64: bool = False,
    metric_map: bool = False,
) -> list[tuple[str, str, int]]:
    """Recursively extract searchable (field_name, text_value, weight) tuples, excluding JSON keys & hashes."""
    out: list[tuple[str, str, int]] = []

    def walk(node: object, key: str, depth: int) -> None:
        if depth > 12 or node is None or isinstance(node, bool):
            return
        if isinstance(node, str):
            text = _collapse(node)
            if not text:
                return
            if not allow_hex64 and _HEX64_RE.fullmatch(text.casefold()):
                return
            out.append((key, text, _field_weight(key)))
            return
        if isinstance(node, (int, float)):
            out.append((key, str(node), _field_weight(key)))
            return
        if isinstance(node, (list, tuple)):
            for item in node:
                walk(item, key, depth + 1)
            return
        if isinstance(node, dict):
            for child_key, child_val in node.items():
                if not isinstance(child_key, str):
                    continue
                if metric_map and depth == 0:
                    if not _is_excluded_key(child_key):
                        out.append(("metric_name", child_key, 3))
                        if isinstance(child_val, (int, float, str)) and not isinstance(child_val, bool):
                            out.append(("metric_value", f"{child_key}={child_val}", 2))
                        else:
                            walk(child_val, child_key, depth + 1)
                    continue
                if _is_excluded_key(child_key):
                    continue
                walk(child_val, child_key, depth + 1)

    walk(value, field_name, 0)
    return out


def _is_word_boundary_hit(term: str, lowered_text: str) -> bool:
    if not term or not term.isascii():
        return term in lowered_text
    return re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", lowered_text) is not None


def term_hits_for_fields(
    parsed: ParsedQuery,
    fields: Sequence[tuple[str, str, int]],
) -> tuple[dict[str, tuple[int, int, str]], int]:
    """Return ({term: (best_weight, exact_word_flag, best_raw_text)}, full_phrase_hit)."""
    if parsed.is_empty or not fields:
        return {}, 0
    hits: dict[str, tuple[int, int, str]] = {}
    full_phrase_hit = 0
    terms = parsed.terms
    full_norm = parsed.normalized_full
    for _field_name, raw_text, weight in fields:
        low = raw_text.casefold()
        if full_norm and full_norm in low:
            full_phrase_hit = 1
        for term in terms:
            if term in low:
                exact_flag = 1 if _is_word_boundary_hit(term, low) else 0
                prev = hits.get(term)
                candidate = (weight, exact_flag, raw_text)
                if prev is None or (weight, exact_flag) > (prev[0], prev[1]):
                    hits[term] = candidate
    return hits, full_phrase_hit


def score_from_term_hits(
    parsed: ParsedQuery,
    hits: dict[str, tuple[int, int, str]],
    full_phrase_hit: int,
) -> MatchScore | None:
    terms = parsed.terms
    if not terms or len(hits) < len(terms):
        return None
    high_weight_hits = sum(1 for weight, _, _ in hits.values() if weight >= 3)
    total_weight = sum(weight for weight, _, _ in hits.values())
    exact_word_hits = sum(exact for _, exact, _ in hits.values())
    best_entry = max(hits.values(), key=lambda item: (item[0], item[1], -len(item[2])))
    return MatchScore(
        sort_key=(len(hits), full_phrase_hit, high_weight_hits, total_weight, exact_word_hits),
        matched_terms=frozenset(hits),
        best_text=best_entry[2],
    )


def score_semantic_fields(
    parsed: ParsedQuery,
    fields: Sequence[tuple[str, str, int]],
) -> MatchScore | None:
    hits, full_phrase_hit = term_hits_for_fields(parsed, fields)
    return score_from_term_hits(parsed, hits, full_phrase_hit)


def extract_snippet(text: str, terms: Sequence[str], *, max_chars: int = 140) -> str:
    clean = _collapse(str(text))
    if not clean:
        return ""
    if len(clean) <= max_chars:
        return clean
    low = clean.casefold()
    pos = -1
    for term in terms:
        if term:
            idx = low.find(term.casefold())
            if idx != -1 and (pos == -1 or idx < pos):
                pos = idx
    if pos == -1:
        return clean[: max_chars - 1].rstrip() + "…"
    half = max(20, (max_chars - 2) // 2)
    start = max(0, pos - half)
    end = min(len(clean), start + max_chars - (2 if start > 0 else 1))
    if end == len(clean):
        start = max(0, end - (max_chars - (1 if start > 0 else 0)))
    snippet = clean[start:end]
    if start > 0:
        space_idx = snippet.find(" ")
        if 0 < space_idx < 18:
            snippet = snippet[space_idx + 1 :]
        snippet = "…" + snippet.lstrip()
    if end < len(clean):
        snippet = snippet.rstrip()
        if len(snippet) >= max_chars:
            snippet = snippet[: max_chars - 1].rstrip()
        snippet = snippet + "…"
    return snippet[:max_chars]


def compact_one_line(*parts: object, max_chars: int = 200) -> str:
    cleaned: list[str] = []
    for part in parts:
        if part is None:
            continue
        text = _collapse(str(part))
        if text and text not in cleaned:
            cleaned.append(text)
    combined = " | ".join(cleaned)
    if len(combined) <= max_chars:
        return combined
    return combined[: max_chars - 1].rstrip() + "…"


def summarize_structured_dict(mapping: object, *, max_chars: int = 180) -> str:
    """Turn a contract/recipe/protocol/stage dict into clean prose, never raw truncated JSON."""
    if isinstance(mapping, str):
        return compact_one_line(mapping, max_chars=max_chars)
    if not isinstance(mapping, dict):
        return compact_one_line(str(mapping), max_chars=max_chars)
    priority_keys = (
        "title", "name", "method_key", "semantic_key", "run_key", "attempt_key",
        "meaning", "purpose", "description", "claim", "summary", "exploration_scope",
        "objective", "completion_criteria", "scope_and_constraints", "procedure", "inputs", "outputs", "split", "notes",
    )
    pieces: list[str] = []
    used: set[str] = set()
    for key in priority_keys:
        if key in mapping and not _is_excluded_key(key):
            rendered = _brief_value(mapping[key])
            if rendered:
                pieces.append(rendered if key in {"title", "name", "meaning", "purpose", "description", "claim", "summary", "exploration_scope", "objective"} else f"{key}: {rendered}")
                used.add(key)
        if sum(len(p) for p in pieces) >= max_chars:
            break
    if not pieces:
        for key in sorted(mapping):
            if key in used or _is_excluded_key(key):
                continue
            rendered = _brief_value(mapping[key])
            if rendered:
                pieces.append(f"{key}: {rendered}")
            if sum(len(p) for p in pieces) >= max_chars:
                break
    return compact_one_line(*pieces, max_chars=max_chars)


def _brief_value(value: object, *, depth: int = 0) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, str):
        text = _collapse(value)
        if _HEX64_RE.fullmatch(text.casefold()):
            return ""
        return text[:100]
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        if depth >= 2:
            return f"{len(value)} items"
        items = [_brief_value(v, depth=depth + 1) for v in value[:4]]
        items = [it for it in items if it]
        return ", ".join(items)
    if isinstance(value, dict):
        if depth >= 2:
            keys = [k for k in value if isinstance(k, str) and not _is_excluded_key(k)][:4]
            return ", ".join(keys)
        parts = []
        for k, v in list(value.items())[:5]:
            if not isinstance(k, str) or _is_excluded_key(k):
                continue
            sub = _brief_value(v, depth=depth + 1)
            if sub:
                parts.append(f"{k}={sub}")
        return "; ".join(parts)
    return ""


def safe_json_dict(raw: object) -> dict[str, object]:
    """Decode a JSON object payload tolerantly, returning {} on malformed input."""
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        loaded = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}
