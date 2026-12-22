from __future__ import annotations

import math
from typing import Any, Optional

from normalization.date_standardizer import parse_iso_date

_MIN_QUOTE_CHARS = 10
_AMBIGUOUS_DEADLINE_ANCHORS = frozenset({"unparsed", "next_hearing", "event_triggered"})


def _is_valid_score(score: Any) -> bool:
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        return False
    val = float(score)
    if math.isnan(val) or math.isinf(val):
        return False
    return 0.0 <= val <= 1.0


def _is_valid_page(page: Any, page_count: Optional[int] = None) -> bool:
    if isinstance(page, bool) or not isinstance(page, int):
        return False
    if page <= 0:
        return False
    if page_count is not None and page_count > 0 and page > page_count:
        return False
    return True


def validate_directive_details(
    directive: dict[str, Any],
    page_count: Optional[int] = None,
    *,
    check_completeness: bool = False,
    require_quote: bool = False,
) -> tuple[bool, list[str]]:
    """Validate a normalized directive dict and return `(is_valid, reasons)`."""
    reasons: list[str] = []

    text = directive.get("directive_text")
    if not isinstance(text, str) or not text.strip():
        reasons.append("Directive text is missing or empty.")

    confidence = directive.get("confidence")
    if not isinstance(confidence, dict) or not confidence:
        reasons.append("Confidence scores are missing or invalid.")
    else:
        for field_name, score in confidence.items():
            if not _is_valid_score(score):
                reasons.append(f"Invalid confidence score for '{field_name}'.")

    source_page = directive.get("source_page")
    if source_page is not None and not _is_valid_page(source_page, page_count):
        if page_count is not None:
            reasons.append(f"Source page '{source_page}' is outside document range (1-{page_count}).")
        else:
            reasons.append(f"Source page '{source_page}' must be a positive integer.")

    deadline = directive.get("deadline_resolved")
    if deadline is not None and str(deadline).strip() != "":
        if parse_iso_date(str(deadline)) is None:
            reasons.append(f"Resolved deadline '{deadline}' is not a valid YYYY-MM-DD date.")

    if check_completeness:
        if source_page is None:
            reasons.append("Source page is missing.")

        if require_quote:
            quote = directive.get("source_quote")
            if not isinstance(quote, str) or len(quote.strip()) < _MIN_QUOTE_CHARS:
                reasons.append("Source quote is missing or shorter than 10 characters.")

        deadline_raw = directive.get("deadline_raw")
        deadline_anchor = directive.get("deadline_anchor")
        if (
            isinstance(deadline_raw, str)
            and deadline_raw.strip()
            and not deadline
            and deadline_anchor in _AMBIGUOUS_DEADLINE_ANCHORS
        ):
            reasons.append(f"Deadline '{deadline_raw.strip()}' could not be resolved to a fixed date.")

    return (len(reasons) == 0, reasons)


def validate_directive(directive: dict[str, Any], page_count: Optional[int] = None) -> bool:
    """Return True if a normalized directive passes structural validation."""
    is_valid, _ = validate_directive_details(directive, page_count=page_count)
    return is_valid


def validate_and_flag(
    directive: dict[str, Any],
    page_count: Optional[int] = None,
    *,
    check_completeness: bool = True,
    require_quote: bool = False,
) -> dict[str, Any]:
    """Validate a directive dict and append deduplicated ambiguity reasons if invalid."""
    is_valid, reasons = validate_directive_details(
        directive,
        page_count=page_count,
        check_completeness=check_completeness,
        require_quote=require_quote,
    )
    if not is_valid:
        directive["ambiguity_flag"] = True
        existing = (directive.get("ambiguity_reason") or "").strip()
        combined = [existing] if existing else []
        for reason in reasons:
            if reason not in existing:
                combined.append(reason)
        directive["ambiguity_reason"] = " ".join(part for part in combined if part).strip()
    return directive
