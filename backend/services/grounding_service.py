from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Optional

_DEHYPHENATE_RE = re.compile(r"([A-Za-z])-\s*[\r\n]+\s*([A-Za-z])")
_SOFT_HYPHEN_RE = re.compile(r"\u00ad\s*")
_DOT_ACRONYM_RE = re.compile(r"\b(?:[A-Za-z]\.){2,}")
_THOUSANDS_COMMA_RE = re.compile(r"(?<=\d),(?=\d{2,})")
_ABBREV_DOT_RE = re.compile(
    r"\b(mr|mrs|ms|dr|hon|no|nos|rs|sl|art|sec|para|cl|dt|etc|vs|v)\."
)
_DECIMAL_DOT_RE = re.compile(r"(?<!\d\.)(?<=\d)\.(?=\d{1,2}(?:\s|$))(?!\.\d)")
_DATE_DOT_RE = re.compile(r"(?<=\d)\.(?=\d)")
_SENTENCE_BOUNDARY_RE = re.compile(r"(?:[.;]+|\r?\n\s*\r?\n)")
_NON_ALNUM_SPECIAL_RE = re.compile(r"[^a-z0-9\x00\x01]+")
_DIGITS_RE = re.compile(r"\d+")

_DECIMAL_PLACEHOLDER = "\x00"
_BOUNDARY_TOKEN = "\x01"
_CROSS_PAGE_SLICE_CHARS = 600
_FUZZY_THRESHOLD = 0.80
_CLAIMED_PAGE_TOLERANCE = 0.03
_MIN_QUOTE_CHARS = 10
_TOP_K_CANDIDATES = 8
_BOUNDARY_LEFT_WORDS = 3
_BOUNDARY_RIGHT_WORDS = 4
_VISION_PAGE_TEXT_THRESHOLD = 250

_NUMERIC_UNIT_FOLLOWERS = frozenset(
    {
        "day",
        "days",
        "week",
        "weeks",
        "month",
        "months",
        "year",
        "years",
        "hour",
        "hours",
        "no",
        "crore",
        "lakh",
        "lakhs",
        "percent",
        "%",
    }
)

_POLARITY_KEEP_TOKENS = frozenset(
    {
        "not",
        "no",
        "nor",
        "never",
        "without",
        "unless",
        "except",
        "none",
        "stay",
        "stayed",
        "dismiss",
        "dismissed",
        "withdrawn",
        "rejected",
        "refused",
        "decline",
        "declined",
        "failed",
        "exempt",
    }
)

_STRICT_POLARITY_TOKENS = frozenset(
    {
        "not",
        "nor",
        "never",
        "without",
        "unless",
        "except",
        "stayed",
        "dismissed",
        "withdrawn",
        "rejected",
    }
)

_SHORT_LEGAL_TOKENS = frozenset(
    {"dc", "cp", "hc", "sc", "oa", "wp", "wa", "ia", "rs", "no"}
)

_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "shall",
        "court",
        "order",
        "orders",
        "dated",
        "under",
        "herein",
        "hereby",
        "thereof",
        "directed",
        "directs",
        "respondent",
        "respondents",
        "petitioner",
        "petitioners",
        "will",
        "would",
        "have",
        "been",
        "also",
        "such",
        "into",
        "upon",
        "about",
    }
)

_CASE_REF_PREFIXES = frozenset(
    {
        "order",
        "case",
        "item",
        "sl",
        "serial",
        "file",
        "para",
        "clause",
        "rule",
        "section",
        "petition",
        "appeal",
        "application",
        "oa",
        "wp",
        "wa",
        "ia",
        "cp",
    }
)


@dataclass(frozen=True)
class _PreparedText:
    norm_text: str
    words: list[str]
    word_set: frozenset[str]
    clause_ids: list[int]
    ends_with_boundary: bool


def _clean_base(text: str) -> str:
    cleaned = unicodedata.normalize("NFKC", text)
    cleaned = _SOFT_HYPHEN_RE.sub("", cleaned)
    cleaned = _DEHYPHENATE_RE.sub(r"\1\2", cleaned)
    cleaned = cleaned.lower()
    cleaned = _DOT_ACRONYM_RE.sub(lambda m: m.group(0).replace(".", ""), cleaned)
    cleaned = _THOUSANDS_COMMA_RE.sub("", cleaned)
    cleaned = _ABBREV_DOT_RE.sub(r"\1 ", cleaned)
    cleaned = _DECIMAL_DOT_RE.sub(_DECIMAL_PLACEHOLDER, cleaned)
    cleaned = _DATE_DOT_RE.sub(" ", cleaned)
    return cleaned


def _prepare_text(text: str) -> _PreparedText:
    """Normalize text once and retain per-word clause IDs for sentence-bounded polarity checks."""
    cleaned = _clean_base(text)
    stripped_tail = cleaned.rstrip()
    ends_with_boundary = bool(
        stripped_tail.endswith((".", ";")) or text.endswith("\n\n")
    )
    cleaned = _SENTENCE_BOUNDARY_RE.sub(f" {_BOUNDARY_TOKEN} ", cleaned)
    cleaned = _NON_ALNUM_SPECIAL_RE.sub(" ", cleaned)
    cleaned = cleaned.replace(_DECIMAL_PLACEHOLDER, ".")

    words: list[str] = []
    clause_ids: list[int] = []
    clause_id = 0
    for tok in cleaned.split():
        if tok == _BOUNDARY_TOKEN:
            if words:
                clause_id += 1
            continue
        words.append(tok)
        clause_ids.append(clause_id)

    return _PreparedText(
        norm_text=" ".join(words),
        words=words,
        word_set=frozenset(words),
        clause_ids=clause_ids,
        ends_with_boundary=ends_with_boundary,
    )


def _normalize(text: str) -> str:
    """Normalize Unicode ligatures, line-wrap hyphens, acronyms, and punctuation."""
    return _prepare_text(text).norm_text


def _tokens_from_words(words: list[str]) -> set[str]:
    """Extract informative lexical tokens, keeping polarity, short legal acronyms, and numbers."""
    kept: set[str] = set()
    for tok in words:
        if tok in _STOPWORDS:
            continue
        if (
            len(tok) >= 4
            or tok in _POLARITY_KEEP_TOKENS
            or tok in _SHORT_LEGAL_TOKENS
            or any(ch.isdigit() for ch in tok)
        ):
            kept.add(tok)
    return kept


def _extract_polarity_tokens_from_words(words: list[str]) -> set[str]:
    """Extract negating polarity tokens, ignoring 'no' when used as a case/item number label."""
    found: set[str] = set()
    n = len(words)
    for idx, word in enumerate(words):
        if word == "cannot":
            found.add("not")
        elif word in _STRICT_POLARITY_TOKENS:
            found.add(word)
        elif word == "no":
            prev_tok = words[idx - 1] if idx > 0 else ""
            next_tok = words[idx + 1] if idx + 1 < n else ""
            if not (next_tok and next_tok[0].isdigit()) and prev_tok not in _CASE_REF_PREFIXES:
                found.add("no")
    return found


def _extract_significant_numbers_from_words(words: list[str]) -> set[str]:
    """Extract numeric tokens with len >= 2, preceded by rs/inr, or followed by deadline/order units."""
    sig: set[str] = set()
    n = len(words)
    for idx, word in enumerate(words):
        prev_tok = words[idx - 1] if idx > 0 else ""
        next_tok = words[idx + 1] if idx + 1 < n else ""
        for num in _DIGITS_RE.findall(word):
            if (
                len(num) >= 2
                or prev_tok in {"rs", "inr"}
                or next_tok in _NUMERIC_UNIT_FOLLOWERS
            ):
                sig.add(num)
    return sig


def _extract_all_numbers_from_words(words: list[str]) -> set[str]:
    nums: set[str] = set()
    for word in words:
        nums.update(_DIGITS_RE.findall(word))
    return nums


def _passes_semantic_guards(
    quote_polarity: set[str],
    quote_sig_nums: set[str],
    text_words: list[str],
    clause_ids: list[int],
    start_idx: int,
    end_idx: int,
) -> tuple[bool, Optional[str]]:
    """Reject matches whose clause-bounded polarity or matched numeric values diverge from quote."""
    left_clause = clause_ids[start_idx]
    ctx_start = start_idx
    for _ in range(_BOUNDARY_LEFT_WORDS):
        if ctx_start > 0 and clause_ids[ctx_start - 1] == left_clause:
            ctx_start -= 1
        else:
            break

    right_clause = clause_ids[end_idx - 1]
    ctx_end = end_idx
    n_words = len(text_words)
    for _ in range(_BOUNDARY_RIGHT_WORDS):
        if ctx_end < n_words and clause_ids[ctx_end] == right_clause:
            ctx_end += 1
        else:
            break

    span_polarity = _extract_polarity_tokens_from_words(text_words[ctx_start:ctx_end])
    if quote_polarity ^ span_polarity:
        return False, "polarity mismatch"
    if quote_sig_nums:
        span_nums = _extract_all_numbers_from_words(text_words[start_idx:end_idx])
        if not quote_sig_nums.issubset(span_nums):
            return False, "numeric mismatch"
    return True, None


def _find_exact_quote_match(
    quote_norm: str,
    quote_words: list[str],
    quote_polarity: set[str],
    quote_sig_nums: set[str],
    prepared: _PreparedText,
) -> tuple[bool, Optional[str]]:
    """Check exact word-bounded quote containment and validate same-clause polarity context."""
    if not prepared.norm_text or f" {quote_norm} " not in f" {prepared.norm_text} ":
        return False, None

    p_words = prepared.words
    q_len = len(quote_words)
    first_word = quote_words[0]
    limit = len(p_words) - q_len + 1
    last_reason: Optional[str] = None

    for idx in range(limit):
        if p_words[idx] != first_word:
            continue
        if p_words[idx : idx + q_len] == quote_words:
            passed, reason = _passes_semantic_guards(
                quote_polarity,
                quote_sig_nums,
                p_words,
                prepared.clause_ids,
                idx,
                idx + q_len,
            )
            if passed:
                return True, None
            last_reason = reason

    return False, last_reason


def _slice_tail_indices(words: list[str], max_chars: int) -> int:
    if not words:
        return 0
    total = 0
    start = len(words)
    for idx in range(len(words) - 1, -1, -1):
        added = len(words[idx]) + (1 if total > 0 else 0)
        if total + added > max_chars and start < len(words):
            break
        total += added
        start = idx
    return start


def _slice_head_end(words: list[str], max_chars: int) -> int:
    if not words:
        return 0
    total = 0
    end = 0
    for idx, word in enumerate(words):
        added = len(word) + (1 if total > 0 else 0)
        if total + added > max_chars and end > 0:
            break
        total += added
        end = idx + 1
    return end


def _build_cross_window(curr_prep: _PreparedText, next_prep: _PreparedText) -> _PreparedText:
    tail_start = _slice_tail_indices(curr_prep.words, _CROSS_PAGE_SLICE_CHARS)
    head_end = _slice_head_end(next_prep.words, _CROSS_PAGE_SLICE_CHARS)

    tail_words = curr_prep.words[tail_start:]
    tail_raw_clauses = curr_prep.clause_ids[tail_start:]
    base_clause = tail_raw_clauses[0] if tail_raw_clauses else 0
    tail_clauses = [cid - base_clause for cid in tail_raw_clauses]

    head_words = next_prep.words[:head_end]
    head_raw_clauses = next_prep.clause_ids[:head_end]
    if tail_clauses:
        last_tail_clause = tail_clauses[-1]
        head_base = head_raw_clauses[0] if head_raw_clauses else 0
        shift = (last_tail_clause + 1) if curr_prep.ends_with_boundary else last_tail_clause
        head_clauses = [cid - head_base + shift for cid in head_raw_clauses]
    else:
        head_clauses = list(head_raw_clauses)

    combined_words = tail_words + head_words
    combined_clauses = tail_clauses + head_clauses
    return _PreparedText(
        norm_text=" ".join(combined_words),
        words=combined_words,
        word_set=frozenset(combined_words),
        clause_ids=combined_clauses,
        ends_with_boundary=next_prep.ends_with_boundary,
    )


def _local_cluster_score(
    quote_tokens: set[str],
    words: list[str],
    cluster_span: int,
) -> float:
    """Fast O(words) two-pointer score measuring max distinct quote tokens in a contiguous span."""
    if not quote_tokens:
        return 1.0
    hits = [idx for idx, word in enumerate(words) if word in quote_tokens]
    if not hits:
        return 0.0

    best = 0
    left = 0
    for right, pos in enumerate(hits):
        while pos - hits[left] >= cluster_span:
            left += 1
        if right - left + 1 > best:
            distinct = len({words[hits[k]] for k in range(left, right + 1)})
            if distinct > best:
                best = distinct
    return best / len(quote_tokens)


def _best_fuzzy_match_in_text(
    sm: difflib.SequenceMatcher,
    quote_words: list[str],
    quote_tokens: set[str],
    quote_polarity: set[str],
    quote_sig_nums: set[str],
    prepared: _PreparedText,
) -> tuple[float, bool, Optional[str]]:
    """Find best contiguous span in `prepared` using reused SequenceMatcher and validate semantic guards."""
    text_words = prepared.words
    if not text_words:
        return 0.0, False, None

    q_len = len(quote_words)
    t_len = len(text_words)

    if t_len <= q_len:
        sm.set_seq1(prepared.norm_text)
        if sm.real_quick_ratio() < 0.50 or sm.quick_ratio() < 0.50:
            return 0.0, False, None
        ratio = sm.ratio()
        passed, reason = _passes_semantic_guards(
            quote_polarity,
            quote_sig_nums,
            text_words,
            prepared.clause_ids,
            0,
            t_len,
        )
        return ratio, passed, reason

    w_coarse = min(t_len, max(q_len, round(q_len * 1.15)))
    step = max(1, q_len // 5)
    starts = list(range(0, t_len - w_coarse + 1, step))
    last_start = t_len - w_coarse
    if not starts or starts[-1] != last_start:
        starts.append(last_start)

    n_quote_tokens = len(quote_tokens)
    min_coarse_token_hits = 0.35 * n_quote_tokens if n_quote_tokens >= 3 else 0.0

    coarse_scores: list[tuple[float, int]] = []
    for pos in starts:
        span_words = text_words[pos : pos + w_coarse]
        if min_coarse_token_hits > 0.0:
            if len(quote_tokens.intersection(span_words)) < min_coarse_token_hits:
                continue
        span = " ".join(span_words)
        sm.set_seq1(span)
        if sm.real_quick_ratio() >= 0.50 and sm.quick_ratio() >= 0.50:
            ratio = sm.ratio()
            if ratio >= 0.50:
                coarse_scores.append((ratio, pos))

    if not coarse_scores:
        return 0.0, False, None

    coarse_scores.sort(key=lambda item: item[0], reverse=True)
    top_starts = [pos for _, pos in coarse_scores[:3]]

    window_sizes = sorted(
        {
            max(1, round(q_len * 0.85)),
            max(1, q_len - 1),
            q_len,
            min(t_len, q_len + 1),
            min(t_len, round(q_len * 1.15)),
        }
    )

    best_ratio = 0.0
    best_range: Optional[tuple[int, int]] = None
    seen: set[tuple[int, int]] = set()

    for anchor in top_starts:
        lo = max(0, anchor - step)
        hi = min(t_len, anchor + step + 1)
        for pos in range(lo, hi):
            for w_size in window_sizes:
                if pos + w_size > t_len:
                    continue
                key = (pos, w_size)
                if key in seen:
                    continue
                seen.add(key)
                span = " ".join(text_words[pos : pos + w_size])
                gate = max(0.60, best_ratio - 0.05)
                sm.set_seq1(span)
                if sm.real_quick_ratio() < gate or sm.quick_ratio() < gate:
                    continue
                ratio = sm.ratio()
                if ratio > best_ratio:
                    best_ratio = ratio
                    best_range = (pos, pos + w_size)

    if best_range is None:
        return 0.0, False, None

    passed, reason = _passes_semantic_guards(
        quote_polarity,
        quote_sig_nums,
        text_words,
        prepared.clause_ids,
        best_range[0],
        best_range[1],
    )
    return best_ratio, passed, reason


def _append_ambiguity_reason(directive: dict[str, Any], message: str) -> None:
    directive["ambiguity_flag"] = True
    existing = (directive.get("ambiguity_reason") or "").strip()
    if message not in existing:
        directive["ambiguity_reason"] = f"{existing} {message}".strip()


@dataclass
class GroundingStats:
    verified: int = 0
    relocated: int = 0
    ungrounded: int = 0
    skipped: int = 0


def ground_directives_against_pdf(
    directives: list[dict[str, Any]],
    pages_text: list[str],
    extraction_mode: str = "text",
    page_numbers: Optional[list[int]] = None,
    vision_pages: Optional[set[int] | list[int]] = None,
) -> GroundingStats:
    """Verify every extracted directive's quote and source_page against real PDF text.

    - `verified`: matched directly on the claimed `source_page` (or adjacent cross-page window).
    - `relocated`: matched on a different page `P`, so `source_page` is auto-corrected to `P`.
    - `ungrounded`: could not match cleanly (or failed polarity/number checks); flagged ambiguous.
    - `skipped`: scanned/image-only PDF has no text layer to verify against; flagged ambiguous.
    """
    stats = GroundingStats()

    if extraction_mode == "native_pdf" or not pages_text or all(not p.strip() for p in pages_text):
        for directive in directives:
            directive["grounding_status"] = "skipped"
            directive["grounding_note"] = (
                "Scanned/image-only PDF extracted via multimodal vision; verify quote manually."
            )
            _append_ambiguity_reason(
                directive,
                "Multimodal vision extraction; source quote was not text-verified.",
            )
            stats.skipped += 1
        return stats

    if page_numbers is not None and len(page_numbers) != len(pages_text):
        raise ValueError(
            f"page_numbers length ({len(page_numbers)}) must match pages_text length ({len(pages_text)})."
        )

    actual_pages = list(page_numbers) if page_numbers is not None else list(range(1, len(pages_text) + 1))
    prepared_pages = [_prepare_text(page) for page in pages_text]

    # Build contiguous cross-page windows only across truly adjacent PDF pages
    cross_windows: list[tuple[int, int, _PreparedText]] = []
    for idx in range(len(prepared_pages) - 1):
        p_curr = actual_pages[idx]
        p_next = actual_pages[idx + 1]
        if p_next != p_curr + 1:
            continue
        win_prep = _build_cross_window(prepared_pages[idx], prepared_pages[idx + 1])
        if win_prep.words:
            cross_windows.append((p_curr, p_next, win_prep))

    page_to_idx = {page_num: idx for idx, page_num in enumerate(actual_pages)}
    vision_page_set: set[int] = set(vision_pages) if vision_pages else set()

    for directive in directives:
        quote_raw = (directive.get("source_quote") or "").strip()
        quote_prep = _prepare_text(quote_raw)
        quote_norm = quote_prep.norm_text

        if not quote_norm or len(quote_norm) < _MIN_QUOTE_CHARS:
            directive["grounding_status"] = "ungrounded"
            directive["grounding_note"] = (
                "Missing or too-short verbatim source_quote; cannot verify against PDF text."
            )
            _append_ambiguity_reason(
                directive,
                "Source quote is missing or too short to be grounded in extracted PDF text.",
            )
            stats.ungrounded += 1
            continue

        quote_words = quote_prep.words
        quote_polarity = _extract_polarity_tokens_from_words(quote_words)
        quote_sig_nums = _extract_significant_numbers_from_words(quote_words)

        claimed_raw = directive.get("source_page")
        claimed_page = (
            claimed_raw
            if isinstance(claimed_raw, int) and not isinstance(claimed_raw, bool)
            else None
        )
        claimed_idx = page_to_idx.get(claimed_page) if claimed_page is not None else None

        if claimed_page is not None and claimed_page in vision_page_set:
            page_non_ws = (
                len("".join(pages_text[claimed_idx].split()))
                if claimed_idx is not None
                else 0
            )
            if page_non_ws < _VISION_PAGE_TEXT_THRESHOLD:
                directive["grounding_status"] = "skipped"
                directive["grounding_note"] = (
                    f"Page {claimed_page} was extracted via multimodal vision "
                    "(empty or insufficient text layer); verify quote manually."
                )
                _append_ambiguity_reason(
                    directive,
                    f"Multimodal vision extraction on page {claimed_page}; "
                    "source quote was not text-verified.",
                )
                stats.skipped += 1
                continue

        # 1. Exact full-quote containment on claimed page N (and adjacent [N-1..N+1] cross-page windows)
        exact_reject_reason: Optional[str] = None
        if claimed_idx is not None:
            matched, reject_reason = _find_exact_quote_match(
                quote_norm, quote_words, quote_polarity, quote_sig_nums, prepared_pages[claimed_idx]
            )
            if reject_reason:
                exact_reject_reason = reject_reason
            if not matched:
                for p_start, p_end, win_prep in cross_windows:
                    if claimed_page in (p_start, p_end):
                        matched, win_reason = _find_exact_quote_match(
                            quote_norm, quote_words, quote_polarity, quote_sig_nums, win_prep
                        )
                        if win_reason:
                            exact_reject_reason = win_reason
                        if matched:
                            break
            if matched:
                directive["grounding_status"] = "verified"
                directive["grounding_note"] = f"Quote verified verbatim on page {claimed_page}."
                stats.verified += 1
                continue

        # 2. Exact full-quote containment across ALL pages & cross-page windows,
        # preferring the LAST matching page (operative order over earlier recital)
        exact_match_page: Optional[int] = None
        for idx, page_prep in enumerate(prepared_pages):
            matched, reject_reason = _find_exact_quote_match(
                quote_norm, quote_words, quote_polarity, quote_sig_nums, page_prep
            )
            if reject_reason:
                exact_reject_reason = reject_reason
            if matched:
                p_num = actual_pages[idx]
                if exact_match_page is None or p_num > exact_match_page:
                    exact_match_page = p_num
        for p_start, _, win_prep in cross_windows:
            matched, win_reason = _find_exact_quote_match(
                quote_norm, quote_words, quote_polarity, quote_sig_nums, win_prep
            )
            if win_reason:
                exact_reject_reason = win_reason
            if matched:
                if exact_match_page is None or p_start > exact_match_page:
                    exact_match_page = p_start

        if exact_match_page is not None:
            old_page = claimed_page
            directive["source_page"] = exact_match_page
            directive["grounding_status"] = "relocated"
            directive["grounding_note"] = (
                f"Auto-corrected source page from {old_page or 'unassigned'} to {exact_match_page} via verbatim quote match."
            )
            stats.relocated += 1
            continue

        # 3. Contiguous sliding-window fuzzy alignment + polarity & number guards
        quote_tokens = _tokens_from_words(quote_words)
        n_quote_tokens = len(quote_tokens)
        cluster_span = max(len(quote_words) + 4, round(len(quote_words) * 1.25))

        claimed_candidates: list[tuple[int, bool, _PreparedText]] = []
        scored_others: list[tuple[float, float, int, _PreparedText]] = []

        for idx, page_prep in enumerate(prepared_pages):
            p_num = actual_pages[idx]
            is_claimed = claimed_page is not None and p_num == claimed_page
            if is_claimed:
                claimed_candidates.append((p_num, True, page_prep))
                continue
            page_overlap = (
                len(quote_tokens & page_prep.word_set) / n_quote_tokens
                if n_quote_tokens > 0
                else 1.0
            )
            if len(prepared_pages) > 30 and n_quote_tokens >= 3 and page_overlap < 0.35:
                continue
            cluster_score = _local_cluster_score(quote_tokens, page_prep.words, cluster_span)
            scored_others.append((cluster_score, page_overlap, p_num, page_prep))

        for p_start, p_end, win_prep in cross_windows:
            is_claimed = claimed_page is not None and claimed_page in (p_start, p_end)
            if is_claimed:
                claimed_candidates.append((p_start, True, win_prep))
                continue
            win_overlap = (
                len(quote_tokens & win_prep.word_set) / n_quote_tokens
                if n_quote_tokens > 0
                else 1.0
            )
            if len(prepared_pages) > 30 and n_quote_tokens >= 3 and win_overlap < 0.35:
                continue
            cluster_score = _local_cluster_score(quote_tokens, win_prep.words, cluster_span)
            scored_others.append((cluster_score, win_overlap, p_start, win_prep))

        # Rank non-claimed candidates by contiguous cluster density, overlap, and page number desc (last-page tie-break)
        scored_others.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        pruned_others = [
            (p_num, False, prep)
            for _, _, p_num, prep in scored_others[:_TOP_K_CANDIDATES]
        ]

        sm = difflib.SequenceMatcher(None, "", quote_norm)

        best_valid_ratio = 0.0
        best_valid_page: Optional[int] = None
        claimed_valid_ratio = 0.0

        best_overall_ratio = 0.0
        best_rejected_ratio = 1.0 if exact_reject_reason else 0.0
        best_rejection_reason: Optional[str] = exact_reject_reason

        # Check claimed page/windows first; early-exit if match is within tolerance of 1.0
        for p_num, is_claimed, text_prep in claimed_candidates:
            ratio, passed, reject_reason = _best_fuzzy_match_in_text(
                sm,
                quote_words,
                quote_tokens,
                quote_polarity,
                quote_sig_nums,
                text_prep,
            )
            if ratio > best_overall_ratio:
                best_overall_ratio = ratio
            if passed and ratio >= _FUZZY_THRESHOLD:
                if ratio > claimed_valid_ratio:
                    claimed_valid_ratio = ratio
                if ratio > best_valid_ratio or (
                    ratio == best_valid_ratio and (best_valid_page is None or p_num > best_valid_page)
                ):
                    best_valid_ratio = ratio
                    best_valid_page = p_num
            elif not passed and ratio > best_rejected_ratio:
                best_rejected_ratio = ratio
                best_rejection_reason = reject_reason

        if claimed_valid_ratio < 1.0 - _CLAIMED_PAGE_TOLERANCE:
            for p_num, _, text_prep in pruned_others:
                ratio, passed, reject_reason = _best_fuzzy_match_in_text(
                    sm,
                    quote_words,
                    quote_tokens,
                    quote_polarity,
                    quote_sig_nums,
                    text_prep,
                )
                if ratio > best_overall_ratio:
                    best_overall_ratio = ratio
                if passed and ratio >= _FUZZY_THRESHOLD:
                    if ratio > best_valid_ratio or (
                        ratio == best_valid_ratio and (best_valid_page is None or p_num > best_valid_page)
                    ):
                        best_valid_ratio = ratio
                        best_valid_page = p_num
                elif not passed and ratio > best_rejected_ratio:
                    best_rejected_ratio = ratio
                    best_rejection_reason = reject_reason

        if best_valid_page is not None:
            if (
                claimed_page is not None
                and claimed_valid_ratio >= _FUZZY_THRESHOLD
                and claimed_valid_ratio >= best_valid_ratio - _CLAIMED_PAGE_TOLERANCE
            ):
                directive["grounding_status"] = "verified"
                directive["grounding_note"] = (
                    f"Matched on page {claimed_page} ({round(claimed_valid_ratio * 100)}% span similarity)."
                )
                stats.verified += 1
                continue

            if claimed_page is not None and best_valid_page == claimed_page:
                directive["grounding_status"] = "verified"
                directive["grounding_note"] = (
                    f"Matched on page {best_valid_page} ({round(best_valid_ratio * 100)}% span similarity)."
                )
                stats.verified += 1
                continue

            old_page = claimed_page
            directive["source_page"] = best_valid_page
            directive["grounding_status"] = "relocated"
            directive["grounding_note"] = (
                f"Auto-corrected source page from {old_page or 'unassigned'} to {best_valid_page} "
                f"({round(best_valid_ratio * 100)}% span similarity)."
            )
            stats.relocated += 1
            continue

        # 4. Ungrounded: keep directive for human review, flag explicitly
        directive["grounding_status"] = "ungrounded"
        if best_rejection_reason and best_rejected_ratio >= _FUZZY_THRESHOLD:
            directive["grounding_note"] = (
                f"Quote rejected due to {best_rejection_reason} against closest PDF span "
                f"({round(best_rejected_ratio * 100)}% similarity). Verify carefully against the original order."
            )
            flag_msg = (
                f"Source quote could not be grounded in extracted PDF text ({best_rejection_reason})."
            )
        else:
            directive["grounding_note"] = (
                f"Quote could not be grounded in PDF text (best span similarity {round(best_overall_ratio * 100)}%). "
                "Verify carefully against the original order."
            )
            flag_msg = "Source quote could not be grounded in extracted PDF text."

        _append_ambiguity_reason(directive, flag_msg)
        stats.ungrounded += 1

    return stats
