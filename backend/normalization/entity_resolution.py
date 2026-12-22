from __future__ import annotations

import re
from typing import Optional, Tuple

from normalization.dept_map import DEPT_MAP


def _clean(raw: str) -> str:
    """Lowercase, strip punctuation, and collapse whitespace."""
    text = raw.lower()
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


# Precompile word-boundary regexes sorted longest-key-first so specific agencies
# (e.g. "karnataka state pollution control board", "dcp") always beat short
# acronyms (e.g. "pcb", "cp", "dc") and never match inside unrelated words
# like "education" ("dc") or "concept" ("cp").
_MATCHERS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(rf"(?<![a-z0-9]){re.escape(_clean(key))}(?![a-z0-9])"),
        canonical,
    )
    for key, canonical in sorted(
        DEPT_MAP.items(),
        key=lambda item: len(_clean(item[0])),
        reverse=True,
    )
    if _clean(key)
]

_CANONICAL_LOOKUP: dict[str, str] = {
    _clean(canonical): canonical for canonical in DEPT_MAP.values()
}

_PREFIX_RE = re.compile(
    r"^(?:the\s+|office\s+of\s+the\s+|respondent\s+(?:no\s*\d+\s*)?)",
    re.IGNORECASE,
)


def resolve_entity(raw_entity: Optional[str]) -> Tuple[Optional[str], bool]:
    """Resolve a raw entity string to a canonical government department name.

    Returns:
        `(resolved_name, ambiguity_flag)` where `ambiguity_flag` is True when
        no deterministic mapping was found.
    """
    if not raw_entity or not raw_entity.strip():
        return None, True

    cleaned = _clean(raw_entity)
    if not cleaned:
        return None, True

    # 1. Exact alias match
    if cleaned in DEPT_MAP:
        return DEPT_MAP[cleaned], False

    # 2. Exact canonical name match
    if cleaned in _CANONICAL_LOOKUP:
        return _CANONICAL_LOOKUP[cleaned], False

    # 3. Strip common leading legal boilerplate and retry exact matches
    stripped = _PREFIX_RE.sub("", cleaned).strip()
    if stripped in DEPT_MAP:
        return DEPT_MAP[stripped], False
    if stripped in _CANONICAL_LOOKUP:
        return _CANONICAL_LOOKUP[stripped], False

    # 4. Word-boundary longest-first match against DEPT_MAP keys
    for pattern, canonical in _MATCHERS:
        if pattern.search(cleaned):
            return canonical, False

    # 5. Word-boundary match against full canonical names
    for canonical_key, canonical in sorted(
        _CANONICAL_LOOKUP.items(),
        key=lambda item: len(item[0]),
        reverse=True,
    ):
        if re.search(rf"(?<![a-z0-9]){re.escape(canonical_key)}(?![a-z0-9])", cleaned):
            return canonical, False

    return raw_entity.strip(), True
