from __future__ import annotations

from typing import Any, Optional

from normalization.date_standardizer import parse_iso_date, standardize_deadline
from normalization.entity_resolution import resolve_entity
from normalization.validator import validate_and_flag


def normalize_extraction(
    raw_extraction: dict[str, Any],
    source: str = "upload",
    fallback_case_number: Optional[str] = None,
    fallback_court: Optional[str] = None,
    fallback_date_of_order: Optional[str] = None,
    pdf_filename: Optional[str] = None,
) -> dict[str, Any]:
    """Deterministically normalize entities, dates, and validation flags on extracted data."""
    normalized = dict(raw_extraction)
    page_count = normalized.get("page_count")

    # Resolve case-level metadata safely
    case_id = (normalized.get("case_id") or "").strip() or (fallback_case_number or "").strip()
    normalized["case_id"] = case_id or None

    court = (normalized.get("court") or "").strip() or (fallback_court or "").strip()
    normalized["court"] = court or None

    raw_order_date = normalized.get("date_of_order") or fallback_date_of_order
    order_date = parse_iso_date(raw_order_date) or (
        parse_iso_date(standardize_deadline(str(raw_order_date)))
        if raw_order_date
        else None
    )
    normalized["date_of_order"] = order_date.isoformat() if order_date else None

    normalized_directives: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_extraction.get("directives") or [], start=1):
        directive = dict(item)
        directive["directive_code"] = directive.get("directive_code") or f"DIR-{idx}"

        # 1. Entity resolution (preserve raw extracted string)
        raw_entity = directive.get("responsible_entity")
        directive["responsible_entity_raw"] = raw_entity.strip() if isinstance(raw_entity, str) and raw_entity.strip() else None
        resolved_entity, entity_ambiguous = resolve_entity(raw_entity)
        directive["responsible_entity"] = resolved_entity
        if entity_ambiguous:
            directive["ambiguity_flag"] = True
            existing_reason = (directive.get("ambiguity_reason") or "").strip()
            msg = (
                f"Entity '{raw_entity}' could not be resolved to a known department."
                if raw_entity
                else "Responsible entity is missing."
            )
            if msg not in existing_reason:
                directive["ambiguity_reason"] = f"{existing_reason} {msg}".strip()

        # 2. Deadline standardization anchored to date_of_order when available
        raw_deadline = directive.get("deadline_raw")
        directive["deadline_raw"] = raw_deadline.strip() if isinstance(raw_deadline, str) and raw_deadline.strip() else None
        directive["deadline_resolved"] = standardize_deadline(
            directive["deadline_raw"],
            reference_date=order_date,
        )

        # 3. Structural validation & flagging (checks page bounds & ISO calendar dates)
        directive = validate_and_flag(directive, page_count=page_count)

        # Ensure source_page is valid or None before persistence
        sp = directive.get("source_page")
        if isinstance(sp, bool) or not isinstance(sp, int) or sp < 1:
            directive["source_page"] = None
        elif isinstance(page_count, int) and page_count > 0 and sp > page_count:
            directive["source_page"] = page_count

        normalized_directives.append(directive)

    normalized["directives"] = normalized_directives
    normalized["source"] = source
    if pdf_filename is not None:
        normalized["pdf_filename"] = pdf_filename

    return normalized
