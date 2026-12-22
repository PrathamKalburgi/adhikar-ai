from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Optional

from dateutil.relativedelta import relativedelta

_WORD_TO_INT: dict[str, int] = {
    "a": 1,
    "an": 1,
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
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "forty-five": 45,
    "sixty": 60,
    "ninety": 90,
}

_NUM_PATTERN = r"(\d+|" + "|".join(sorted(_WORD_TO_INT.keys(), key=len, reverse=True)) + r")"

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

_FORTNIGHT_RE = re.compile(r"\b(?:within|in)\s+(?:a|one)\s+fortnight\b|\bfortnight\s+from\b", re.IGNORECASE)
_YEARS_RE = re.compile(
    rf"(?:\b(?:within|in|next)\s+{_NUM_PATTERN}\s+years?\b|\b{_NUM_PATTERN}\s+years?\s+from\b)",
    re.IGNORECASE,
)
_MONTHS_RE = re.compile(
    rf"(?:\b(?:within|in|next)\s+{_NUM_PATTERN}\s+months?\b|\b{_NUM_PATTERN}\s+months?\s+from\b)",
    re.IGNORECASE,
)
_WEEKS_RE = re.compile(
    rf"(?:\b(?:within|in|next)\s+{_NUM_PATTERN}\s+weeks?\b|\b{_NUM_PATTERN}\s+weeks?\s+from\b)",
    re.IGNORECASE,
)
_DAYS_RE = re.compile(
    rf"(?:\b(?:within|in|next)\s+{_NUM_PATTERN}\s+days?\b|\b{_NUM_PATTERN}\s+days?\s+from\b)",
    re.IGNORECASE,
)
_IMMEDIATELY_RE = re.compile(
    r"\bimmediately\b|\bforthwith\b|\bat once\b|\burgently\b",
    re.IGNORECASE,
)


def _to_int(value: str) -> Optional[int]:
    token = value.lower().strip()
    if token in _WORD_TO_INT:
        return _WORD_TO_INT[token]
    try:
        parsed = int(token)
        return parsed if parsed >= 0 else None
    except ValueError:
        return None


def _first_match_int(match: re.Match[str]) -> Optional[int]:
    for group in match.groups():
        if group is not None:
            return _to_int(group)
    return None


def _safe_date(year: int, month: int, day: int) -> Optional[date]:
    try:
        return date(year, month, day)
    except ValueError:
        return None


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


def standardize_deadline(
    raw_deadline: Optional[str],
    reference_date: Optional[date] = None,
    today: Optional[date] = None,
) -> Optional[str]:
    """Convert a raw court deadline expression into an ISO date string (YYYY-MM-DD).

    Relative deadlines are anchored to `reference_date` (typically the judgment's
    `date_of_order`), falling back to `today` or `date.today()`.
    Returns `None` when the expression is empty or cannot be parsed reliably.
    """
    if not raw_deadline or not raw_deadline.strip():
        return None

    raw = raw_deadline.strip()
    base = reference_date or today or date.today()

    # Exact ISO date (rejects impossible dates like 2024-02-31)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        parsed = parse_iso_date(raw)
        return parsed.isoformat() if parsed else None

    # Embedded ISO date (e.g. "on or before 2025-06-30")
    m = _ISO_RE.search(raw)
    if m:
        parsed = _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if parsed:
            return parsed.isoformat()

    # Indian numeric date DD.MM.YYYY / DD/MM/YYYY / DD-MM-YYYY
    m = _DMY_NUMERIC_RE.search(raw)
    if m:
        parsed = _safe_date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        if parsed:
            return parsed.isoformat()

    # Textual DD Month YYYY (e.g. "31st March 2025", "on or before 15 Nov, 2024")
    m = _DMY_TEXT_RE.search(raw)
    if m:
        month = _MONTH_MAP.get(m.group(2).lower())
        if month:
            parsed = _safe_date(int(m.group(3)), month, int(m.group(1)))
            if parsed:
                return parsed.isoformat()

    # Textual Month DD, YYYY (e.g. "March 31, 2025")
    m = _MDY_TEXT_RE.search(raw)
    if m:
        month = _MONTH_MAP.get(m.group(1).lower())
        if month:
            parsed = _safe_date(int(m.group(3)), month, int(m.group(2)))
            if parsed:
                return parsed.isoformat()

    # Relative: fortnight
    if _FORTNIGHT_RE.search(raw):
        return (base + timedelta(days=14)).isoformat()

    # Relative: years (calendar-exact via relativedelta)
    m = _YEARS_RE.search(raw)
    if m:
        count = _first_match_int(m)
        if count is not None and count > 0:
            return (base + relativedelta(years=count)).isoformat()

    # Relative: months (calendar-exact via relativedelta)
    m = _MONTHS_RE.search(raw)
    if m:
        count = _first_match_int(m)
        if count is not None and count > 0:
            return (base + relativedelta(months=count)).isoformat()

    # Relative: weeks
    m = _WEEKS_RE.search(raw)
    if m:
        count = _first_match_int(m)
        if count is not None and count > 0:
            return (base + timedelta(days=count * 7)).isoformat()

    # Relative: days
    m = _DAYS_RE.search(raw)
    if m:
        count = _first_match_int(m)
        if count is not None and count >= 0:
            return (base + timedelta(days=count)).isoformat()

    # Urgent directives -> 7-day compliance window per project spec
    if _IMMEDIATELY_RE.search(raw):
        return (base + timedelta(days=7)).isoformat()

    return None


# Backwards-compatible alias
standardize_date = standardize_deadline
