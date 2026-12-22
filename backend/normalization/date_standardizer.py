from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

from dateutil.relativedelta import relativedelta


@dataclass(frozen=True)
class DeadlineResolution:
    """Structured result of resolving a raw court deadline expression."""

    resolved_date: Optional[str]
    anchor_type: str
    is_ambiguous: bool
    note: Optional[str] = None


_SINGLE_WORDS: dict[str, int] = {
    "a": 1,
    "an": 1,
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
}

_TENS_WORDS: dict[str, int] = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}

_UNIT_WORDS: dict[str, int] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
}

_TENS_ALT = "|".join(_TENS_WORDS.keys())
_UNIT_ALT = "|".join(_UNIT_WORDS.keys())
_SINGLE_ALT = "|".join(sorted(_SINGLE_WORDS.keys(), key=len, reverse=True))
_COMPOUND_WORD_PATTERN = rf"(?:{_TENS_ALT})(?:[-\s]+(?:{_UNIT_ALT}))?"
_HUNDRED_WORD_PATTERN = (
    rf"(?:(?:{_SINGLE_ALT})\s+)?hundred(?:\s+(?:and\s+)?(?:{_COMPOUND_WORD_PATTERN}|{_SINGLE_ALT}))?"
)
_NUM_PATTERN = rf"(\d+|{_HUNDRED_WORD_PATTERN}|{_COMPOUND_WORD_PATTERN}|{_SINGLE_ALT})"

_ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DMY_NUMERIC_RE = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b")

_MONTH_MAP: dict[str, int] = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}
_MONTH_PATTERN = r"(" + "|".join(sorted(_MONTH_MAP.keys(), key=len, reverse=True)) + r")"

_DMY_TEXT_RE = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH_PATTERN},?\s+(\d{{4}})\b",
    re.IGNORECASE,
)
_MDY_TEXT_RE = re.compile(
    rf"\b{_MONTH_PATTERN}\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b",
    re.IGNORECASE,
)

_PAREN_NUM_WORD_RE = re.compile(r"\b(\d+)\s*\(\s*[a-zA-Z][a-zA-Z\s-]*\s*\)")
_PAREN_WORD_NUM_RE = re.compile(r"\b([a-zA-Z][a-zA-Z\s-]*?)\s*\(\s*(\d+)\s*\)")

_FORTNIGHT_NUM_RE = re.compile(rf"\b{_NUM_PATTERN}\s+fortnights?\b", re.IGNORECASE)
_FORTNIGHT_BARE_RE = re.compile(r"\bfortnight\b", re.IGNORECASE)
_DURATION_RE = re.compile(
    rf"\b{_NUM_PATTERN}\s+(years?|months?|weeks?|days?)\b",
    re.IGNORECASE,
)

_RECEIPT_OF_COPY_RE = re.compile(
    r"\breceipt\s+of\s+(?:a\s+)?(?:certified\s+|authenticated\s+)?copy\b|\bfrom\s+(?:the\s+)?date\s+of\s+receipt\b",
    re.IGNORECASE,
)
_IMMEDIATELY_RE = re.compile(
    r"\bimmediately\b|\bforthwith\b|\bat once\b|\burgently\b",
    re.IGNORECASE,
)
_NEXT_HEARING_RE = re.compile(
    r"\b(?:next\s+(?:date\s+of\s+)?(?:hearing|listing)|next\s+listing|next\s+date)\b",
    re.IGNORECASE,
)
_EVENT_TRIGGERED_RE = re.compile(
    r"\b(?:as\s+expeditiously\s+as\s+possible|expeditiously|at\s+the\s+earliest|"
    r"without\s+(?:any\s+)?delay|reasonable\s+(?:time|period)|(?:until|till)\s+further\s+orders)\b",
    re.IGNORECASE,
)


def _to_int(value: str) -> Optional[int]:
    token = re.sub(r"\s+", " ", value.lower().strip())
    if token in _SINGLE_WORDS:
        return _SINGLE_WORDS[token]
    if token in _TENS_WORDS:
        return _TENS_WORDS[token]
    m_hundred = re.fullmatch(
        r"(?:(?P<mult>[a-z]+)\s+)?hundred(?:\s+(?:and\s+)?(?P<rem>.+))?",
        token,
    )
    if m_hundred:
        mult_str = m_hundred.group("mult")
        mult = _SINGLE_WORDS.get(mult_str) if mult_str else 1
        if mult is None or mult <= 0:
            return None
        rem_str = m_hundred.group("rem")
        rem = _to_int(rem_str) if rem_str else 0
        if rem is None or rem >= 100:
            return None
        return mult * 100 + rem
    parts = re.split(r"[-\s]+", token)
    if len(parts) == 2 and parts[0] in _TENS_WORDS and parts[1] in _UNIT_WORDS:
        return _TENS_WORDS[parts[0]] + _UNIT_WORDS[parts[1]]
    try:
        parsed = int(token)
        return parsed if parsed >= 0 else None
    except ValueError:
        return None


def _safe_date(year: int, month: int, day: int) -> Optional[date]:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _collapse_parenthetical_numbers(text: str) -> str:
    """Collapse Indian legal doublets like '4 (four)' or 'three (3)' for duration parsing."""
    normalized = text.replace("’", "'").replace("‘", "'")
    normalized = _PAREN_NUM_WORD_RE.sub(r"\1", normalized)
    normalized = _PAREN_WORD_NUM_RE.sub(r"\2", normalized)
    return normalized


def _extract_relative_delta(raw: str) -> Optional[timedelta | relativedelta]:
    """Extract a relative duration delta from Indian legal deadline phrasing."""
    cleaned = _collapse_parenthetical_numbers(raw)

    m_fn = _FORTNIGHT_NUM_RE.search(cleaned)
    if m_fn:
        count = _to_int(m_fn.group(1))
        if count is not None and count > 0:
            return timedelta(days=count * 14)
    if _FORTNIGHT_BARE_RE.search(cleaned):
        return timedelta(days=14)

    for match in _DURATION_RE.finditer(cleaned):
        count = _to_int(match.group(1))
        unit = match.group(2).lower()
        if count is None:
            continue
        if unit.startswith("year") and count > 0:
            return relativedelta(years=count)
        if unit.startswith("month") and count > 0:
            return relativedelta(months=count)
        if unit.startswith("week") and count > 0:
            return timedelta(days=count * 7)
        if unit.startswith("day") and count >= 0:
            return timedelta(days=count)

    return None


def _extract_literal_dates(raw: str) -> list[date]:
    """Extract all valid calendar dates in text order without overlapping spans."""
    found: list[tuple[int, int, date]] = []

    for m in _ISO_RE.finditer(raw):
        parsed = _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if parsed:
            found.append((m.start(), m.end(), parsed))

    for m in _DMY_NUMERIC_RE.finditer(raw):
        parsed = _safe_date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        if parsed:
            found.append((m.start(), m.end(), parsed))

    for m in _DMY_TEXT_RE.finditer(raw):
        month = _MONTH_MAP.get(m.group(2).lower())
        if month:
            parsed = _safe_date(int(m.group(3)), month, int(m.group(1)))
            if parsed:
                found.append((m.start(), m.end(), parsed))

    for m in _MDY_TEXT_RE.finditer(raw):
        month = _MONTH_MAP.get(m.group(1).lower())
        if month:
            parsed = _safe_date(int(m.group(3)), month, int(m.group(2)))
            if parsed:
                found.append((m.start(), m.end(), parsed))

    found.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    deduped: list[date] = []
    last_end = -1
    for start, end, parsed in found:
        if start >= last_end:
            deduped.append(parsed)
            last_end = end
    return deduped


def parse_iso_date(value: object) -> Optional[date]:
    """Strictly parse a YYYY-MM-DD string or date object into a date."""
    if value is None:
        return None
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def resolve_deadline(
    raw_deadline: Optional[str],
    reference_date: Optional[date] = None,
    today: Optional[date] = None,
) -> DeadlineResolution:
    """Resolve a raw court deadline expression into a structured DeadlineResolution.

    Relative durations are evaluated before embedded literal dates so expressions
    like 'within 6 weeks from the date of order dated 01.02.2020' resolve relative
    to the cited order date instead of returning the order date itself.
    """
    if not raw_deadline or not raw_deadline.strip():
        return DeadlineResolution(
            resolved_date=None,
            anchor_type="none",
            is_ambiguous=False,
            note=None,
        )

    raw = raw_deadline.strip()
    base = reference_date or today or date.today()

    # Exact ISO date fast-path (rejects impossible dates like 2024-02-31)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        parsed = parse_iso_date(raw)
        if parsed:
            return DeadlineResolution(
                resolved_date=parsed.isoformat(),
                anchor_type="explicit_date",
                is_ambiguous=False,
                note=None,
            )
        return DeadlineResolution(
            resolved_date=None,
            anchor_type="unparsed",
            is_ambiguous=True,
            note=f"Invalid calendar date in deadline: '{raw}'.",
        )

    # 1. Receipt-of-copy anchored deadlines (only compute tentative date if reference exists)
    if _RECEIPT_OF_COPY_RE.search(raw):
        delta = _extract_relative_delta(raw)
        literal_dates = _extract_literal_dates(raw)
        copy_anchor = literal_dates[-1] if literal_dates else reference_date
        resolved = (
            (copy_anchor + delta).isoformat()
            if (copy_anchor is not None and delta is not None)
            else None
        )
        return DeadlineResolution(
            resolved_date=resolved,
            anchor_type="receipt_of_copy",
            is_ambiguous=True,
            note="Clock runs from receipt of certified copy, not order date.",
        )

    # 2. Relative durations BEFORE embedded literal dates
    delta = _extract_relative_delta(raw)
    if delta is not None:
        literal_dates = _extract_literal_dates(raw)
        anchor = literal_dates[-1] if literal_dates else base
        return DeadlineResolution(
            resolved_date=(anchor + delta).isoformat(),
            anchor_type="order_date",
            is_ambiguous=False,
            note=None,
        )

    # 3. Embedded explicit dates and date ranges (ranges resolve to end date)
    literal_dates = _extract_literal_dates(raw)
    if literal_dates:
        return DeadlineResolution(
            resolved_date=literal_dates[-1].isoformat(),
            anchor_type="explicit_date",
            is_ambiguous=False,
            note=None,
        )

    # 4. Urgent unspecified directives -> 7-day compliance window pending review
    if _IMMEDIATELY_RE.search(raw):
        return DeadlineResolution(
            resolved_date=(base + timedelta(days=7)).isoformat(),
            anchor_type="urgent_unspecified",
            is_ambiguous=True,
            note="No numeric deadline stated; defaulted to 7 days pending reviewer confirmation.",
        )

    # 5. Next hearing / listing anchored deadlines
    if _NEXT_HEARING_RE.search(raw):
        return DeadlineResolution(
            resolved_date=None,
            anchor_type="next_hearing",
            is_ambiguous=True,
            note="Deadline anchored to next court hearing; no calendar date specified.",
        )

    # 6. Event-triggered / open-ended deadlines
    if _EVENT_TRIGGERED_RE.search(raw):
        return DeadlineResolution(
            resolved_date=None,
            anchor_type="event_triggered",
            is_ambiguous=True,
            note="Event-triggered or open-ended deadline; no fixed calendar date.",
        )

    # 7. Unparseable non-empty expression
    return DeadlineResolution(
        resolved_date=None,
        anchor_type="unparsed",
        is_ambiguous=True,
        note=f"Could not parse deadline expression: '{raw}'.",
    )


def standardize_deadline(
    raw_deadline: Optional[str],
    reference_date: Optional[date] = None,
    today: Optional[date] = None,
) -> Optional[str]:
    """Convert a raw court deadline expression into an ISO date string (YYYY-MM-DD)."""
    return resolve_deadline(raw_deadline, reference_date=reference_date, today=today).resolved_date


# Backwards-compatible alias
standardize_date = standardize_deadline
