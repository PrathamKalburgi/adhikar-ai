from __future__ import annotations

import re
from typing import Any, Optional

from normalization.date_standardizer import parse_iso_date, resolve_deadline, standardize_deadline
from normalization.entity_resolution import resolve_entities
from normalization.validator import validate_and_flag


def _append_ambiguity_reason(directive: dict[str, Any], reason: str) -> None:
    """Mark directive ambiguous and append a deduplicated reason."""
    directive["ambiguity_flag"] = True
    existing = (directive.get("ambiguity_reason") or "").strip()
    if reason and reason not in existing:
        directive["ambiguity_reason"] = f"{existing} {reason}".strip() if existing else reason


def _normalize_directive_text_key(text: object) -> str:
    if not isinstance(text, str):
        return ""
    return re.sub(r"\s+", " ", text.strip().lower()).strip(" .;")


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
    seen_texts: dict[str, str] = {}

    for idx, item in enumerate(raw_extraction.get("directives") or [], start=1):
        directive = dict(item)
        directive["directive_code"] = directive.get("directive_code") or f"DIR-{idx}"
        kind_raw = directive.get("directive_kind")
        directive["directive_kind"] = (
            kind_raw.strip() if isinstance(kind_raw, str) and kind_raw.strip() else "operative"
        )

        # 1. Multi-entity resolution (prefer responsible_entities list, fall back to responsible_entity)
        raw_entities_list = directive.get("responsible_entities")
        raw_entity_str = directive.get("responsible_entity")
        entity_inputs: list[str] = []
        if isinstance(raw_entities_list, list):
            entity_inputs = [
                s.strip() for s in raw_entities_list if isinstance(s, str) and s.strip()
            ]
        if not entity_inputs and isinstance(raw_entity_str, str) and raw_entity_str.strip():
            entity_inputs = [raw_entity_str.strip()]

        if isinstance(raw_entity_str, str) and raw_entity_str.strip():
            directive["responsible_entity_raw"] = raw_entity_str.strip()
        elif entity_inputs:
            directive["responsible_entity_raw"] = ", ".join(entity_inputs)
        else:
            directive["responsible_entity_raw"] = None

        resolved_entities: list[str] = []
        seen_entities: set[str] = set()
        entity_ambiguous = False
        if not entity_inputs:
            entity_ambiguous = True
        else:
            for raw_ent in entity_inputs:
                ents, item_ambiguous = resolve_entities(raw_ent)
                if item_ambiguous:
                    entity_ambiguous = True
                for ent in ents:
                    if ent not in seen_entities:
                        seen_entities.add(ent)
                        resolved_entities.append(ent)

        directive["responsible_entities"] = resolved_entities
        directive["responsible_entity"] = ", ".join(resolved_entities) if resolved_entities else None

        if entity_ambiguous:
            msg = (
                f"Entity '{directive['responsible_entity_raw']}' could not be resolved to a known department."
                if directive["responsible_entity_raw"]
                else "Responsible entity is missing."
            )
            _append_ambiguity_reason(directive, msg)

        # 2. Deadline resolution anchored to date_of_order when available
        raw_deadline = directive.get("deadline_raw")
        cleaned_deadline = (
            raw_deadline.strip()
            if isinstance(raw_deadline, str) and raw_deadline.strip()
            else None
        )
        directive["deadline_raw"] = cleaned_deadline
        dl_res = resolve_deadline(cleaned_deadline, reference_date=order_date)
        directive["deadline_resolved"] = dl_res.resolved_date
        directive["deadline_anchor"] = dl_res.anchor_type
        if dl_res.is_ambiguous and dl_res.note:
            _append_ambiguity_reason(directive, dl_res.note)

        # 3. Structural + completeness validation (preserves out-of-range source_page for grounding)
        directive = validate_and_flag(
            directive,
            page_count=page_count,
            check_completeness=True,
            require_quote=True,
        )

        # Only coerce non-integer / non-positive source_page to None; never clamp > page_count
        sp = directive.get("source_page")
        if isinstance(sp, bool) or not isinstance(sp, int) or sp < 1:
            directive["source_page"] = None

        # 4. Flag duplicate directive text within the same case without dropping
        text_key = _normalize_directive_text_key(directive.get("directive_text"))
        if text_key:
            first_code = seen_texts.get(text_key)
            if first_code is not None:
                _append_ambiguity_reason(
                    directive,
                    f"Duplicate directive text within case (matches {first_code}).",
                )
            else:
                seen_texts[text_key] = directive["directive_code"]

        normalized_directives.append(directive)

    normalized["directives"] = normalized_directives
    normalized["source"] = source
    if pdf_filename is not None:
        normalized["pdf_filename"] = pdf_filename

    return normalized
