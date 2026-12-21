"""Pure-Python linear ReDoS-free lexical search, time-neutral relevance scoring, and compact prose formatting for RG."""
from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
import json
import re
from typing import Any

MAX_QUERY_LENGTH = 1024
MAX_ORDINARY_TERMS = 32
MAX_CJK_SEGMENT_CHARS = 32
_MAX_BIGRAM_POSITIONS_PER_KEY = 64

_HEX40_OR_64_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_EDGE_PUNCT = " \t\r\n,;:!?()[]{}<>\"'。，；：！？（）【】《》、"
_COMPOUND_SPLIT_RE = re.compile(r"[-_/.:]+")
_ASCII_RUN_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z._/:+-]*")
_DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")
_NUM_RE = re.compile(r"^\d+(?:\.\d+)?(?:e[+-]?\d+)?$")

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
_EXCLUDED_SUFFIXES = (
    "_hash",
    "_hashes",
    "_receipt",
    "_receipt_ref",
    "_receipt_hash",
    "_signature",
    "_at",
)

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
    "paper_id",
    "disposition",
    "obligation",
    "purpose",
    "target_key",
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
    "essence",
    "big_picture",
    "reframing",
    "cycle_focus",
    "rationale",
})


@dataclass(frozen=True)
class ParsedQuery:
    raw: str
    phrases: tuple[str, ...]
    tokens: tuple[str, ...]
    normalized_full: str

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


def _is_cjk(ch: str) -> bool:
    code = ord(ch)
    return (
        0x3400 <= code <= 0x4DBF
        or 0x4E00 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0x20000 <= code <= 0x2A6DF
        or 0x2A700 <= code <= 0x2B73F
        or 0x2B740 <= code <= 0x2B81F
        or 0x2B820 <= code <= 0x2CEAF
    )


def _is_ascii_alnum(ch: str) -> bool:
    return ("0" <= ch <= "9") or ("a" <= ch <= "z") or ("A" <= ch <= "Z")


def _is_ascii_ident_char(ch: str) -> bool:
    return _is_ascii_alnum(ch) or ch in "._/:+-"


def _extract_quoted_and_remainder(raw: str) -> tuple[list[str], str]:
    """Extract double-quoted phrases in a single linear pass (no backtracking regex)."""
    phrases: list[str] = []
    seen_phrases: set[str] = set()
    remainder_parts: list[str] = []
    n = len(raw)
    i = 0
    while i < n:
        q1 = raw.find('"', i)
        if q1 == -1:
            remainder_parts.append(raw[i:])
            break
        q2 = raw.find('"', q1 + 1)
        if q2 == -1:
            # Unmatched quote stays in remainder.
            remainder_parts.append(raw[i:])
            break
        remainder_parts.append(raw[i:q1])
        remainder_parts.append(" ")
        phrase = _collapse(raw[q1 + 1 : q2]).casefold()
        if phrase and phrase not in seen_phrases:
            seen_phrases.add(phrase)
            phrases.append(phrase)
        i = q2 + 1
    return phrases, "".join(remainder_parts)


def _split_mixed_token(piece: str) -> list[str]:
    """Split unspaced ASCII-identifier/DOI/number runs from contiguous CJK runs."""
    out: list[str] = []
    n = len(piece)
    i = 0
    while i < n:
        ch = piece[i]
        if _is_cjk(ch):
            start = i
            while i < n and _is_cjk(piece[i]):
                i += 1
            seg = piece[start:i]
            if len(seg) > MAX_CJK_SEGMENT_CHARS:
                seg = seg[:MAX_CJK_SEGMENT_CHARS]
            if seg:
                out.append(seg.casefold())
        elif _is_ascii_alnum(ch):
            start = i
            while i < n and _is_ascii_ident_char(piece[i]):
                i += 1
            seg = piece[start:i].strip("._/:+-").casefold()
            if seg:
                out.append(seg)
        else:
            # Other scripts (e.g. Greek, Cyrillic, accented Latin) stay contiguous until ASCII/CJK/punct.
            start = i
            while i < n and not _is_cjk(piece[i]) and not _is_ascii_alnum(piece[i]) and piece[i] not in _EDGE_PUNCT:
                i += 1
            if i == start:
                i += 1
            else:
                seg = piece[start:i].strip(_EDGE_PUNCT).casefold()
                if seg:
                    out.append(seg)
    return out


def parse_query(query: str) -> ParsedQuery:
    raw_full = query.strip() if isinstance(query, str) else ""
    if not raw_full:
        return ParsedQuery(raw="", phrases=(), tokens=(), normalized_full="")
    raw = raw_full[:MAX_QUERY_LENGTH]
    phrases, remainder = _extract_quoted_and_remainder(raw)
    tokens: list[str] = []
    seen_tokens: set[str] = set(phrases)
    for part in remainder.split():
        cleaned = part.strip(_EDGE_PUNCT)
        if not cleaned:
            continue
        has_cjk = any(_is_cjk(ch) for ch in cleaned)
        has_ascii_alnum = any(_is_ascii_alnum(ch) for ch in cleaned)
        if has_cjk and has_ascii_alnum:
            pieces = _split_mixed_token(cleaned)
        elif has_cjk:
            pieces = [cleaned[:MAX_CJK_SEGMENT_CHARS].casefold()]
        else:
            norm = cleaned.casefold()
            pieces = [norm] if norm else []
        for piece in pieces:
            if not piece or piece in seen_tokens:
                continue
            seen_tokens.add(piece)
            tokens.append(piece)
            if len(tokens) >= MAX_ORDINARY_TERMS:
                break
        if len(tokens) >= MAX_ORDINARY_TERMS:
            break
    full = _collapse(raw.replace('"', " ")).casefold()
    if not phrases and not tokens:
        tokens.append(raw.casefold())
    return ParsedQuery(
        raw=raw,
        phrases=tuple(phrases),
        tokens=tuple(tokens),
        normalized_full=full,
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


def is_hex40_or_64(text: str) -> bool:
    return bool(_HEX40_OR_64_RE.fullmatch(text.casefold()))


def extract_semantic_fields(
    value: object,
    *,
    field_name: str = "",
    metric_map: bool = False,
) -> list[tuple[str, str, int]]:
    """Recursively extract searchable (field_name, text_value, weight) tuples, excluding JSON keys & 40/64-hex hashes."""
    out: list[tuple[str, str, int]] = []

    def walk(node: object, key: str, depth: int) -> None:
        if depth > 12 or node is None or isinstance(node, bool):
            return
        if isinstance(node, str):
            text = _collapse(node)
            if not text:
                return
            if is_hex40_or_64(text):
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


def _is_boundary_match(term: str, low: str) -> bool:
    """Linear str.find check for ASCII word / numeric / DOI boundaries (zero regex backtracking)."""
    tlen = len(term)
    if tlen == 0:
        return False
    is_doi = bool(_DOI_RE.fullmatch(term))
    is_num = bool(_NUM_RE.fullmatch(term))
    n = len(low)
    start = 0
    while True:
        idx = low.find(term, start)
        if idx == -1:
            return False
        end = idx + tlen
        left_ok = idx == 0 or not _is_ascii_alnum(low[idx - 1])
        if end == n:
            right_ok = True
        else:
            nxt = low[end]
            if is_doi:
                if _is_ascii_alnum(nxt):
                    right_ok = False
                elif nxt in "._/-" and end + 1 < n and _is_ascii_alnum(low[end + 1]):
                    right_ok = False
                else:
                    right_ok = True
            elif is_num:
                if _is_ascii_alnum(nxt):
                    right_ok = False
                elif nxt == "." and end + 1 < n and ("0" <= low[end + 1] <= "9"):
                    right_ok = False
                else:
                    right_ok = True
            else:
                right_ok = not _is_ascii_alnum(nxt)
        if left_ok and right_ok:
            return True
        start = idx + 1


def _is_compound_identifier(term: str) -> bool:
    if not term.isascii():
        return False
    if _DOI_RE.fullmatch(term) or _NUM_RE.fullmatch(term):
        return False
    return any(sep in term for sep in ("_", "-", "/", ".", ":"))


def _match_compound_identifier(term: str, low: str) -> tuple[bool, int]:
    """Return (matched, full_exact_flag) for compound ASCII identifier using linear str.find cursor."""
    if _is_boundary_match(term, low):
        return True, 1
    parts = [p for p in _COMPOUND_SPLIT_RE.split(term) if p]
    if len(parts) < 2:
        return False, 0
    pos = 0
    n = len(low)
    for part in parts:
        plen = len(part)
        while True:
            found = low.find(part, pos)
            if found == -1:
                return False, 0
            end = found + plen
            left_ok = found == 0 or not _is_ascii_alnum(low[found - 1])
            right_ok = end == n or not _is_ascii_alnum(low[end])
            if left_ok and right_ok:
                pos = end
                break
            pos = found + 1
    return True, 0


def _match_cjk_lis_bigrams(term: str, low: str) -> bool:
    """Patience-sorting LIS over query 2-gram positions in low, requiring >= 50% coverage."""
    seg = term[:MAX_CJK_SEGMENT_CHARS]
    if len(seg) < 4:
        return seg in low
    bigrams = [seg[i : i + 2] for i in range(len(seg) - 1)]
    total = len(bigrams)
    if total == 0:
        return False
    needed = (total + 1) // 2
    # Quick filter: count unique bigrams present at all before building LIS sequence.
    present_count = 0
    positions_map: dict[str, list[int]] = {}
    for bg in bigrams:
        if bg in positions_map:
            present_count += 1
            continue
        first = low.find(bg)
        if first == -1:
            continue
        present_count += 1
        pos_list: list[int] = []
        cursor = first
        while cursor != -1 and len(pos_list) < _MAX_BIGRAM_POSITIONS_PER_KEY:
            pos_list.append(cursor)
            cursor = low.find(bg, cursor + 1)
        positions_map[bg] = pos_list
    if present_count < needed:
        return False
    # Patience-sorting LIS; iterate each bigram's occurrences in descending order so
    # a single occurrence cannot extend itself across distinct query positions.
    tails: list[int] = []
    for bg in bigrams:
        occ = positions_map.get(bg)
        if not occ:
            continue
        for pos in reversed(occ):
            idx = bisect_left(tails, pos)
            if idx == len(tails):
                tails.append(pos)
            else:
                tails[idx] = pos
        if len(tails) >= needed:
            return True
    return len(tails) >= needed


def _match_single_term(term: str, low: str, *, is_phrase: bool) -> tuple[bool, int, int]:
    """Return (matched, exact_flag, word_boundary_flag) for one term against lowered text."""
    if not term:
        return False, 0, 0
    if _DOI_RE.fullmatch(term) or _NUM_RE.fullmatch(term):
        if _is_boundary_match(term, low):
            return True, 1, 1
        return False, 0, 0
    if is_phrase:
        if term not in low:
            return False, 0, 0
        # Check ASCII edge boundaries when the phrase starts/ends with ASCII alnum.
        tlen = len(term)
        n = len(low)
        start = 0
        boundary_hit = 0
        check_left = _is_ascii_alnum(term[0])
        check_right = _is_ascii_alnum(term[-1])
        while True:
            idx = low.find(term, start)
            if idx == -1:
                break
            left_ok = (not check_left) or idx == 0 or not _is_ascii_alnum(low[idx - 1])
            end = idx + tlen
            right_ok = (not check_right) or end == n or not _is_ascii_alnum(low[end])
            if left_ok and right_ok:
                boundary_hit = 1
                break
            start = idx + 1
        return True, 1, boundary_hit
    if all(_is_cjk(ch) for ch in term):
        if term in low:
            return True, 1, 1
        if len(term) >= 4 and _match_cjk_lis_bigrams(term, low):
            return True, 0, 0
        return False, 0, 0
    if _is_compound_identifier(term):
        matched, exact = _match_compound_identifier(term, low)
        return matched, exact, exact
    if term.isascii() and any(_is_ascii_alnum(ch) for ch in term):
        if _is_boundary_match(term, low):
            return True, 1, 1
        return False, 0, 0
    if term in low:
        return True, 1, 1
    return False, 0, 0


def required_term_hits(total_terms: int) -> int:
    """1-2 terms require all; >=3 terms require max(2, ceil(N/2))."""
    if total_terms <= 0:
        return 0
    if total_terms <= 2:
        return total_terms
    return max(2, (total_terms + 1) // 2)


def term_hits_for_fields(
    parsed: ParsedQuery,
    fields: Sequence[tuple[str, str, int]],
) -> tuple[dict[str, tuple[int, int, str]], int]:
    """Return ({term: (best_weight, exact_flag, best_raw_text)}, full_phrase_hit)."""
    if parsed.is_empty or not fields:
        return {}, 0
    hits: dict[str, tuple[int, int, str]] = {}
    full_phrase_hit = 0
    phrase_set = set(parsed.phrases)
    terms = parsed.terms
    full_norm = parsed.normalized_full
    for _field_name, raw_text, weight in fields:
        low = raw_text.casefold()
        if full_norm and full_norm in low:
            full_phrase_hit = 1
        for term in terms:
            matched, exact_flag, boundary_flag = _match_single_term(
                term, low, is_phrase=term in phrase_set
            )
            if not matched:
                continue
            prev = hits.get(term)
            # Pack exact_flag and boundary_flag into a single comparable int (exact=2, boundary=1)
            quality = (exact_flag << 1) | boundary_flag
            candidate = (weight, quality, raw_text)
            if prev is None or (weight, quality) > (prev[0], prev[1]):
                hits[term] = candidate
    return hits, full_phrase_hit


def score_from_term_hits(
    parsed: ParsedQuery,
    hits: dict[str, tuple[int, int, str]],
    full_phrase_hit: int,
) -> MatchScore | None:
    terms = parsed.terms
    if not terms:
        return None
    # All quoted phrases must match.
    for phrase in parsed.phrases:
        if phrase not in hits:
            return None
    total_terms = len(terms)
    matched_count = len(hits)
    if matched_count < required_term_hits(total_terms):
        return None
    all_matched = 1 if matched_count == total_terms else 0
    coverage_scaled = (matched_count * 1000) // total_terms
    exact_phrase_or_full_id = 1 if (full_phrase_hit or any((q & 2) for _, q, _ in hits.values())) else 0
    total_weight = sum(weight for weight, _, _ in hits.values())
    word_boundary_hits = sum(1 for _, q, _ in hits.values() if (q & 1))
    best_entry = max(hits.values(), key=lambda item: (item[0], item[1], -len(item[2])))
    return MatchScore(
        sort_key=(
            all_matched,
            coverage_scaled,
            exact_phrase_or_full_id,
            total_weight,
            word_boundary_hits,
        ),
        matched_terms=frozenset(hits),
        best_text=best_entry[2],
    )


def score_semantic_fields(
    parsed: ParsedQuery,
    fields: Sequence[tuple[str, str, int]],
) -> MatchScore | None:
    hits, full_phrase_hit = term_hits_for_fields(parsed, fields)
    return score_from_term_hits(parsed, hits, full_phrase_hit)


def search_sort_key(
    score: MatchScore,
    primary_key: str,
    *,
    tie_priority: int | None = None,
) -> tuple[object, ...]:
    """Time-neutral ascending sort key: higher score first, optional level priority before primary_key."""
    base = tuple(-x for x in score.sort_key)
    if tie_priority is not None:
        return (*base, int(tie_priority), str(primary_key))
    return (*base, str(primary_key))


def iter_target_manifests_streaming(
    connection: Any,
    sql: Any,
    params: Mapping[str, object] | None = None,
    *,
    chunk_size: int = 64,
) -> Iterator[tuple[Any, dict[str, object]]]:
    """Stream completion manifests one chunk at a time so callers extract minimal fields and release JSON immediately."""
    result = connection.execute(sql, params or {})
    try:
        while True:
            rows = result.fetchmany(chunk_size)
            if not rows:
                break
            for row in rows:
                raw = getattr(row, "result_document_json", None)
                doc = safe_json_dict(raw)
                yield row, doc
    finally:
        result.close()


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
                pieces.append(
                    rendered
                    if key in {"title", "name", "meaning", "purpose", "description", "claim", "summary", "exploration_scope", "objective"}
                    else f"{key}: {rendered}"
                )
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
        if is_hex40_or_64(text):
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
