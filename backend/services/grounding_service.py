from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def _normalize(text: str) -> str:
    return _NON_ALNUM_RE.sub(" ", text.lower()).strip()


def _tokens(text: str) -> set[str]:
    return {tok for tok in _normalize(text).split() if len(tok) >= 4}


def _best_token_overlap(needle_tokens: set[str], page_text_norm: str) -> float:
    if not needle_tokens:
        return 0.0
    page_words = set(page_text_norm.split())
    return len(needle_tokens & page_words) / len(needle_tokens)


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
) -> GroundingStats:
    """Verify every extracted directive's quote and source_page against real PDF text.

    - `verified`: matched directly on the claimed `source_page`.
    - `relocated`: matched on a different page `P`, so `source_page` is auto-corrected to `P`.
    - `ungrounded`: could not match anywhere in the extracted text; directive is flagged ambiguous.
    - `skipped`: scanned/image-only PDF has no text layer to verify against.
    """
    stats = GroundingStats()

    if extraction_mode == "native_pdf" or not pages_text or all(not p.strip() for p in pages_text):
        for directive in directives:
            directive["grounding_status"] = "skipped"
            directive["grounding_note"] = (
                "Scanned/image-only PDF extracted via multimodal vision; verify quote manually."
            )
            stats.skipped += 1
        return stats

    normalized_pages = [_normalize(page) for page in pages_text]

    for directive in directives:
        quote_raw = (directive.get("source_quote") or "").strip()
        text_raw = (directive.get("directive_text") or "").strip()
        claimed_page = directive.get("source_page")
        claimed_idx = (
            claimed_page - 1
            if isinstance(claimed_page, int) and not isinstance(claimed_page, bool) and 1 <= claimed_page <= len(normalized_pages)
            else None
        )

        # Build normalized match candidate (prefer verbatim quote, fall back to directive text)
        quote_norm = _normalize(quote_raw)
        snippet_norm = " ".join(quote_norm.split()[:12]) if quote_norm else ""
        anchor_tokens = _tokens(quote_raw or text_raw)

        # 1. Exact/prefix match on claimed page
        if claimed_idx is not None and snippet_norm and snippet_norm in normalized_pages[claimed_idx]:
            directive["grounding_status"] = "verified"
            directive["grounding_note"] = f"Quote verified verbatim on page {claimed_idx + 1}."
            stats.verified += 1
            continue

        # 2. Exact/prefix match on ANY page (auto-correct wrong source_page!)
        relocated_idx = None
        if snippet_norm and len(snippet_norm) >= 12:
            for idx, page_norm in enumerate(normalized_pages):
                if snippet_norm in page_norm:
                    relocated_idx = idx
                    break

        if relocated_idx is not None:
            old_page = claimed_page
            directive["source_page"] = relocated_idx + 1
            directive["grounding_status"] = "relocated"
            directive["grounding_note"] = (
                f"Auto-corrected source page from {old_page or 'unassigned'} to {relocated_idx + 1} via quote match."
            )
            stats.relocated += 1
            continue

        # 3. High token-overlap match (handles hyphenation / line-wrap differences in court PDFs)
        best_idx = None
        best_score = 0.0
        for idx, page_norm in enumerate(normalized_pages):
            score = _best_token_overlap(anchor_tokens, page_norm)
            if score > best_score:
                best_score = score
                best_idx = idx

        # Slight preference for claimed page if it clears threshold and ties closely
        if claimed_idx is not None:
            claimed_score = _best_token_overlap(anchor_tokens, normalized_pages[claimed_idx])
            if claimed_score >= 0.72 and claimed_score >= best_score - 0.05:
                directive["grounding_status"] = "verified"
                directive["grounding_note"] = (
                    f"Matched on page {claimed_idx + 1} ({round(claimed_score * 100)}% lexical overlap)."
                )
                stats.verified += 1
                continue

        if best_idx is not None and best_score >= 0.72:
            if claimed_idx is None or best_idx != claimed_idx:
                old_page = claimed_page
                directive["source_page"] = best_idx + 1
                directive["grounding_status"] = "relocated"
                directive["grounding_note"] = (
                    f"Auto-corrected source page from {old_page or 'unassigned'} to {best_idx + 1} "
                    f"({round(best_score * 100)}% lexical overlap)."
                )
                stats.relocated += 1
            else:
                directive["grounding_status"] = "verified"
                directive["grounding_note"] = (
                    f"Matched on page {best_idx + 1} ({round(best_score * 100)}% lexical overlap)."
                )
                stats.verified += 1
            continue

        # 4. Ungrounded: keep directive for human review, flag explicitly
        directive["grounding_status"] = "ungrounded"
        directive["grounding_note"] = (
            f"Quote could not be grounded in PDF text (best overlap {round(best_score * 100)}%). "
            "Verify carefully against the original order."
        )
        directive["ambiguity_flag"] = True
        existing_reason = (directive.get("ambiguity_reason") or "").strip()
        flag_msg = "Source quote could not be grounded in extracted PDF text."
        if flag_msg not in existing_reason:
            directive["ambiguity_reason"] = f"{existing_reason} {flag_msg}".strip()
        stats.ungrounded += 1

    return stats
