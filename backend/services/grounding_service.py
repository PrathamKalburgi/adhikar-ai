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
_DECIMAL_DOT_RE = re.compile(r"(?<!\d\.)(?<=\d)\.(?=\d{1,2}(?:\s|$))(?!\.\d)")
_NON_ALNUM_DOT_RE = re.compile(r"[^a-z0-9.\x00]+")
_DIGITS_RE = re.compile(r"\d+")

_DECIMAL_PLACEHOLDER = "\x00"
_CROSS_PAGE_SLICE_CHARS = 600
_FUZZY_THRESHOLD = 0.80
_CLAIMED_PAGE_TOLERANCE = 0.03
_MIN_QUOTE_CHARS = 10

_POLARITY_KEEP_TOKENS = frozenset(
    {
        "not",
        "no",
        "nor",
        "never",
        "without",
        "unless",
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


def _normalize(text: str) -> str:
    """Normalize Unicode ligatures, line-wrap hyphens, acronyms, and punctuation."""
    cleaned = unicodedata.normalize("NFKC", text)
    cleaned = _SOFT_HYPHEN_RE.sub("", cleaned)
    cleaned = _DEHYPHENATE_RE.sub(r"\1\2", cleaned)
    cleaned = cleaned.lower()
    cleaned = _DOT_ACRONYM_RE.sub(lambda m: m.group(0).replace(".", ""), cleaned)
    cleaned = _THOUSANDS_COMMA_RE.sub("", cleaned)
    cleaned = _NON_ALNUM_DOT_RE.sub(" ", cleaned)
    cleaned = _DECIMAL_DOT_RE.sub(_DECIMAL_PLACEHOLDER, cleaned)
    cleaned = cleaned.replace(".", " ").replace(_DECIMAL_PLACEHOLDER, ".")
    return " ".join(cleaned.split())


def _tokens(text: str) -> set[str]:
    """Extract informative lexical tokens, keeping polarity, short legal acronyms, and numbers."""
    kept: set[str] = set()
    for tok in _normalize(text).split():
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


def _best_token_overlap(needle_tokens: set[str], page_text_norm: str) -> float:
    if not needle_tokens:
        return 0.0
    page_words = set(page_text_norm.split())
    return len(needle_tokens & page_words) / len(needle_tokens)


def _extract_polarity_tokens(norm_text: str) -> set[str]:
    """Extract negating polarity tokens, ignoring 'no' when used as a case/item number label."""
    words = norm_text.split()
    found: set[str] = set()
    for idx, word in enumerate(words):
        if word == "cannot":
            found.add("not")
        elif word in _STRICT_POLARITY_TOKENS:
            found.add(word)
        elif word == "no":
            prev_tok = words[idx - 1] if idx > 0 else ""
            next_tok = words[idx + 1] if idx + 1 < len(words) else ""
            if not (next_tok and next_tok[0].isdigit()) and prev_tok not in _CASE_REF_PREFIXES:
                found.add("no")
    return found


def _extract_significant_numbers(norm_text: str) -> set[str]:
    """Extract numeric tokens with len >= 2 or preceded by currency marker rs/inr."""
    words = norm_text.split()
    sig: set[str] = set()
    for idx, word in enumerate(words):
        prev_tok = words[idx - 1] if idx > 0 else ""
        for num in _DIGITS_RE.findall(word):
            if len(num) >= 2 or prev_tok in {"rs", "inr"}:
                sig.add(num)
    return sig


def _extract_all_numbers(norm_text: str) -> set[str]:
    return set(_DIGITS_RE.findall(norm_text))


def _passes_semantic_guards(
    quote_polarity: set[str],
    quote_sig_nums: set[str],
    span_norm: str,
) -> tuple[bool, Optional[str]]:
    """Reject matches whose polarity or critical numeric values diverge from the quote."""
    span_polarity = _extract_polarity_tokens(span_norm)
    if quote_polarity ^ span_polarity:
        return False, "polarity mismatch"
    if quote_sig_nums:
        span_nums = _extract_all_numbers(span_norm)
        if not quote_sig_nums.issubset(span_nums):
            return False, "numeric mismatch"
    return True, None


def _contains_exact_quote(quote_norm: str, candidate_norm: str) -> bool:
    return bool(quote_norm and candidate_norm and f" {quote_norm} " in f" {candidate_norm} ")


def _slice_tail_words(text_norm: str, max_chars: int) -> str:
    if len(text_norm) <= max_chars:
        return text_norm
    sliced = text_norm[-max_chars:]
    first_space = sliced.find(" ")
    return sliced[first_space + 1 :] if first_space != -1 else sliced


def _slice_head_words(text_norm: str, max_chars: int) -> str:
    if len(text_norm) <= max_chars:
        return text_norm
    sliced = text_norm[:max_chars]
    last_space = sliced.rfind(" ")
    return sliced[:last_space] if last_space != -1 else sliced


def _best_fuzzy_match_in_text(
    quote_norm: str,
    quote_words: list[str],
    quote_polarity: set[str],
    quote_sig_nums: set[str],
    text_norm: str,
) -> tuple[float, bool, Optional[str]]:
    """Find best contiguous span in `text_norm` and validate semantic guards on it."""
    if not text_norm:
        return 0.0, False, None

    text_words = text_norm.split()
    q_len = len(quote_words)
    t_len = len(text_words)

    if t_len <= q_len:
        ratio = difflib.SequenceMatcher(None, quote_norm, text_norm).ratio()
        passed, reason = _passes_semantic_guards(quote_polarity, quote_sig_nums, text_norm)
        return ratio, passed, reason

    w_coarse = min(t_len, max(q_len, round(q_len * 1.15)))
    step = max(1, q_len // 5)
    starts = list(range(0, t_len - w_coarse + 1, step))
    last_start = t_len - w_coarse
    if not starts or starts[-1] != last_start:
        starts.append(last_start)

    coarse_scores: list[tuple[float, int]] = []
    for pos in starts:
        span = " ".join(text_words[pos : pos + w_coarse])
        sm = difflib.SequenceMatcher(None, quote_norm, span)
        if sm.quick_ratio() >= 0.55:
            coarse_scores.append((sm.ratio(), pos))
        else:
            coarse_scores.append((0.0, pos))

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
    best_span = ""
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
                sm = difflib.SequenceMatcher(None, quote_norm, span)
                if sm.quick_ratio() < max(0.60, best_ratio - 0.05):
                    continue
                ratio = sm.ratio()
                if ratio > best_ratio:
                    best_ratio = ratio
                    best_span = span

    if not best_span:
        return 0.0, False, None

    passed, reason = _passes_semantic_guards(quote_polarity, quote_sig_nums, best_span)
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
    normalized_pages = [_normalize(page) for page in pages_text]

    # Build contiguous cross-page windows only across truly adjacent PDF pages
    # Each entry: (start_page_num, end_page_num, window_norm_text)
    cross_windows: list[tuple[int, int, str]] = []
    for idx in range(len(normalized_pages) - 1):
        p_curr = actual_pages[idx]
        p_next = actual_pages[idx + 1]
        if p_next != p_curr + 1:
            continue
        tail = _slice_tail_words(normalized_pages[idx], _CROSS_PAGE_SLICE_CHARS)
        head = _slice_head_words(normalized_pages[idx + 1], _CROSS_PAGE_SLICE_CHARS)
        joined = f"{tail} {head}".strip()
        if joined:
            cross_windows.append((p_curr, p_next, joined))

    page_to_idx = {page_num: idx for idx, page_num in enumerate(actual_pages)}

    for directive in directives:
        quote_raw = (directive.get("source_quote") or "").strip()
        quote_norm = _normalize(quote_raw)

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

        claimed_raw = directive.get("source_page")
        claimed_page = (
            claimed_raw
            if isinstance(claimed_raw, int) and not isinstance(claimed_raw, bool)
            else None
        )
        claimed_idx = page_to_idx.get(claimed_page) if claimed_page is not None else None

        # 1. Exact full-quote containment on claimed page N (and adjacent [N-1..N+1] cross-page windows)
        if claimed_idx is not None:
            exact_on_claimed = _contains_exact_quote(quote_norm, normalized_pages[claimed_idx])
            if not exact_on_claimed:
                for p_start, p_end, win_norm in cross_windows:
                    if claimed_page in (p_start, p_end) and _contains_exact_quote(quote_norm, win_norm):
                        exact_on_claimed = True
                        break
            if exact_on_claimed:
                directive["grounding_status"] = "verified"
                directive["grounding_note"] = f"Quote verified verbatim on page {claimed_page}."
                stats.verified += 1
                continue

        # 2. Exact full-quote containment across ALL pages & cross-page windows,
        # preferring the LAST matching page (operative order over earlier recital)
        exact_match_page: Optional[int] = None
        for idx, page_norm in enumerate(normalized_pages):
            if _contains_exact_quote(quote_norm, page_norm):
                p_num = actual_pages[idx]
                if exact_match_page is None or p_num > exact_match_page:
                    exact_match_page = p_num
        for p_start, _, win_norm in cross_windows:
            if _contains_exact_quote(quote_norm, win_norm):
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
        quote_words = quote_norm.split()
        quote_tokens = _tokens(quote_raw)
        quote_polarity = _extract_polarity_tokens(quote_norm)
        quote_sig_nums = _extract_significant_numbers(quote_norm)

        # Build candidate entries: (attributed_page, touches_claimed, text_norm)
        candidates: list[tuple[int, bool, str]] = []
        for idx, page_norm in enumerate(normalized_pages):
            p_num = actual_pages[idx]
            is_claimed = claimed_page is not None and p_num == claimed_page
            if not is_claimed and len(normalized_pages) > 30 and len(quote_tokens) >= 3:
                if _best_token_overlap(quote_tokens, page_norm) < 0.35:
                    continue
            candidates.append((p_num, is_claimed, page_norm))

        for p_start, p_end, win_norm in cross_windows:
            is_claimed = claimed_page is not None and claimed_page in (p_start, p_end)
            if not is_claimed and len(normalized_pages) > 30 and len(quote_tokens) >= 3:
                if _best_token_overlap(quote_tokens, win_norm) < 0.35:
                    continue
            candidates.append((p_start, is_claimed, win_norm))

        best_valid_ratio = 0.0
        best_valid_page: Optional[int] = None
        claimed_valid_ratio = 0.0

        best_overall_ratio = 0.0
        best_rejected_ratio = 0.0
        best_rejection_reason: Optional[str] = None

        for p_num, is_claimed, text_norm in candidates:
            ratio, passed, reject_reason = _best_fuzzy_match_in_text(
                quote_norm,
                quote_words,
                quote_polarity,
                quote_sig_nums,
                text_norm,
            )
            if ratio > best_overall_ratio:
                best_overall_ratio = ratio
            if passed and ratio >= _FUZZY_THRESHOLD:
                if is_claimed and ratio > claimed_valid_ratio:
                    claimed_valid_ratio = ratio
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
