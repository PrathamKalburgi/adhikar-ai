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


def _phrase_to_regex(phrase: str) -> re.Pattern[str]:
    """Compile a case-insensitive boundary-safe regex preserving internal connectors."""
    tokens = re.findall(r"[A-Za-z0-9]+|&|,", phrase.lower())
    parts: list[str] = []
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        if tok in ("&", ","):
            idx += 1
            continue
        if parts:
            prev_raw_idx = idx - 1
            connectors: list[str] = []
            while prev_raw_idx >= 0 and tokens[prev_raw_idx] in ("&", ","):
                connectors.append(tokens[prev_raw_idx])
                prev_raw_idx -= 1
            if "&" in connectors:
                parts.append(r"(?:\s*&\s*|\s+and\s+|\s+)")
            elif "," in connectors:
                parts.append(r"(?:\s*,\s*|\s+)")
            else:
                parts.append(r"[\s.-]+")
        if tok == "and" and parts:
            parts.append(r"(?:and|&)")
        else:
            parts.append(re.escape(tok))
        idx += 1

    body = "".join(parts)
    return re.compile(rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])", re.IGNORECASE)


# Unified longest-first dictionary across BOTH DEPT_MAP keys and canonical names
_UNIFIED_PHRASES: dict[str, str] = {}
for _canonical in DEPT_MAP.values():
    _UNIFIED_PHRASES[_clean(_canonical)] = _canonical
for _key, _canonical in DEPT_MAP.items():
    _UNIFIED_PHRASES.setdefault(_clean(_key), _canonical)

# Build regex matchers from raw source strings (preserving internal ',' and '&')
_RAW_ENTRY_PAIRS: list[tuple[str, str]] = [
    *((canonical, canonical) for canonical in dict.fromkeys(DEPT_MAP.values())),
    *DEPT_MAP.items(),
]
_DEDUPED_RAW_PAIRS: dict[str, tuple[str, str]] = {}
for _src, _canon in _RAW_ENTRY_PAIRS:
    _norm = _clean(_src)
    if _norm and _norm not in _DEDUPED_RAW_PAIRS:
        _DEDUPED_RAW_PAIRS[_norm] = (_src, _canon)

_ENTITY_MATCHERS: list[tuple[re.Pattern[str], str]] = [
    (_phrase_to_regex(src), canon)
    for _norm, (src, canon) in sorted(
        _DEDUPED_RAW_PAIRS.items(),
        key=lambda item: len(item[0]),
        reverse=True,
    )
]

# Non-DEPT_MAP multi-word phrases containing ',', '&', or 'and' that must not split
_PROTECTED_PHRASES: tuple[str, ...] = (
    "Ministry of Environment, Forest and Climate Change",
    "Environment, Forest and Climate Change",
    "Water Supply & Sewerage Board",
    "Water Supply and Sewerage Board",
    "Health & Family Welfare",
    "Health and Family Welfare",
    "Forest & Environment",
    "Forest and Environment",
    "Roads and Buildings",
    "Roads & Buildings",
    "Town and Country Planning",
    "Housing and Urban Development",
    "Personnel and Administrative Reforms",
    "Science and Technology",
    "Food and Civil Supplies",
    "Women and Child Development",
    "Labour and Employment",
    "Youth Services and Sports",
    "Law and Order",
    "Art and Culture",
)
_PROTECTED_MATCHERS: list[re.Pattern[str]] = [
    _phrase_to_regex(phrase)
    for phrase in sorted(_PROTECTED_PHRASES, key=len, reverse=True)
]

# Generic offices where a leading state/district or trailing ', <Place>' qualifier
# meaningfully identifies the jurisdiction and must be preserved.
_JURISDICTION_PRESERVING_CANONICALS: frozenset[str] = frozenset(
    {
        "Office of the District Collector",
        "Office of the District Magistrate",
        "Tahsildar Office",
        "Sub-Registrar Office",
        "Municipal Corporation",
        "Pollution Control Board",
        "Public Works Department",
        "Department of Revenue",
        "Department of Forest & Environment",
        "Department of Health & Family Welfare",
        "Department of Education",
        "Department of Urban Development",
        "Home Department",
        "State Police Department",
    }
)

_LEADING_NOISE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"^(?:the\s+)?learned\s+(?:additional\s+|government\s+|senior\s+)?counsel\s+for\s+",
        re.IGNORECASE,
    ),
    re.compile(r"^(?:the\s+)?(?:office|o/o)\s+of\s+(?:the\s+)?", re.IGNORECASE),
    re.compile(
        r"^(?:the\s+)?respondents?\s*(?:nos?\.?\s*\d+(?:\s*(?:,|&|and|to)\s*\d+)*)?\s*[:,-]?\s+",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:the\s+)?(?:petitioners?|appellants?)\s*(?:nos?\.?\s*\d+)?\s*[:,-]?\s+",
        re.IGNORECASE,
    ),
    re.compile(r"^the\s+", re.IGNORECASE),
)

_INSTITUTIONAL_KEYWORD_RE = re.compile(
    r"\b(?:state|ministry|department|dept|board|authority|corporation|council|"
    r"commission|tribunal|police|office|collector|magistrate|court|committee|"
    r"respondent|petitioner|appellant|government|govt|agency|directorate|"
    r"secretariat|university|institute|hospital|bank|railways|telecom|municipal)\b",
    re.IGNORECASE,
)

_STATE_GOV_PREFIX_RE = re.compile(
    r"^(?:state|government|govt\.?)\s+of\s+([A-Za-z][A-Za-z\s.&-]{1,40})$",
    re.IGNORECASE,
)
_SEPARATOR_SPLIT_RE = re.compile(
    r"\s*(;|,|(?<!\b[oc])/(?![oc]\b)|&|\band\b)\s*",
    re.IGNORECASE,
)
_PLACEHOLDER_RE = re.compile(r"\x00([EP])(\d+)\x00")


def _strip_leading_noise(text: str) -> str:
    """Repeatedly strip legal boilerplate prefixes without erasing the entire string."""
    current = text.strip().strip(",").strip()
    while current:
        changed = False
        for pattern in _LEADING_NOISE_PATTERNS:
            candidate = pattern.sub("", current, count=1).strip().lstrip(",:-").strip()
            if candidate and candidate != current:
                current = candidate
                changed = True
                break
        if not changed:
            break
    if current.startswith("(") and current.endswith(")") and len(current) > 2:
        inner = current[1:-1].strip()
        if inner:
            current = inner
    return current


def _is_bare_place_qualifier(text: str) -> bool:
    """Return True for short location names like 'Vellore' or 'Bengaluru'."""
    cleaned = text.strip().strip(".,;:")
    if not cleaned or _PLACEHOLDER_RE.search(cleaned):
        return False
    if _INSTITUTIONAL_KEYWORD_RE.search(cleaned):
        return False
    words = cleaned.split()
    return 1 <= len(words) <= 3


def _mask_spans(text: str) -> tuple[str, dict[str, tuple[str, str]]]:
    """Mask longest-first entity matches and protected multi-word phrases."""
    spans: list[tuple[int, int, str, str]] = []  # (start, end, kind, value)
    occupied: list[tuple[int, int]] = []

    def _overlaps(start: int, end: int) -> bool:
        return any(not (end <= o_start or start >= o_end) for o_start, o_end in occupied)

    for pattern, canonical in _ENTITY_MATCHERS:
        for match in pattern.finditer(text):
            s, e = match.span()
            if not _overlaps(s, e):
                occupied.append((s, e))
                spans.append((s, e, "E", canonical))

    for pattern in _PROTECTED_MATCHERS:
        for match in pattern.finditer(text):
            s, e = match.span()
            if not _overlaps(s, e):
                occupied.append((s, e))
                spans.append((s, e, "P", match.group(0)))

    spans.sort(key=lambda item: item[0])
    tokens: dict[str, tuple[str, str]] = {}
    out_parts: list[str] = []
    cursor = 0
    for idx, (start, end, kind, val) in enumerate(spans):
        out_parts.append(text[cursor:start])
        marker = f"\x00{kind}{idx}\x00"
        tokens[marker] = (kind, val)
        out_parts.append(marker)
        cursor = end
    out_parts.append(text[cursor:])
    return "".join(out_parts), tokens


def _restore_placeholders(text: str, tokens: dict[str, tuple[str, str]]) -> str:
    return _PLACEHOLDER_RE.sub(
        lambda m: tokens.get(m.group(0), ("", m.group(0)))[1],
        text,
    )


def _strip_noise_preserving_markers(text: str, tokens: dict[str, tuple[str, str]]) -> str:
    """Strip leading legal noise from text that may contain masked markers."""
    current = text.strip().strip(",").strip()
    while current:
        changed = False
        for pattern in _LEADING_NOISE_PATTERNS:
            candidate = pattern.sub("", current, count=1).strip().lstrip(",:-").strip()
            if candidate and candidate != current:
                current = candidate
                changed = True
                break
        if not changed:
            break
    if current.startswith("(") and current.endswith(")") and len(current) > 2:
        inner = current[1:-1].strip()
        if inner:
            current = inner
    return current


def _extract_jurisdiction_prefix(prefix: str) -> Optional[str]:
    """Return a clean jurisdiction qualifier from a prefix (including 'State of <Name>')."""
    cleaned = _strip_leading_noise(prefix).strip(",:- ")
    if not cleaned:
        return None
    m = _STATE_GOV_PREFIX_RE.match(cleaned)
    if m:
        place = m.group(1).strip(" .,-:")
        if place and not _INSTITUTIONAL_KEYWORD_RE.search(place):
            return place
        return None
    if not _INSTITUTIONAL_KEYWORD_RE.search(cleaned):
        return cleaned
    return None


def _resolve_segment(segment: str, tokens: dict[str, tuple[str, str]]) -> list[tuple[str, bool]]:
    """Resolve all distinct entities within a single split segment in source order."""
    cleaned_seg = _strip_noise_preserving_markers(segment, tokens)
    if not cleaned_seg:
        return []

    entity_markers = [
        m for m in _PLACEHOLDER_RE.finditer(cleaned_seg)
        if tokens.get(m.group(0), ("", ""))[0] == "E"
    ]
    if not entity_markers:
        restored = _restore_placeholders(cleaned_seg, tokens)
        restored = _strip_leading_noise(restored)
        return [(restored, True)] if restored else []

    results: list[tuple[str, bool]] = []
    for idx, marker in enumerate(entity_markers):
        canonical = tokens[marker.group(0)][1]
        prev_end = entity_markers[idx - 1].end() if idx > 0 else 0
        prefix_raw = cleaned_seg[prev_end:marker.start()].strip()
        prefix_restored = _restore_placeholders(prefix_raw, tokens)

        jurisdiction = (
            _extract_jurisdiction_prefix(prefix_restored)
            if canonical in _JURISDICTION_PRESERVING_CANONICALS
            else None
        )
        if jurisdiction:
            if canonical.startswith("Office of the "):
                results.append((f"{canonical}, {jurisdiction}", False))
            else:
                results.append((f"{jurisdiction} {canonical}", False))
        else:
            results.append((canonical, False))

    return results


def resolve_entities(raw_entity: Optional[str]) -> tuple[list[str], bool]:
    """Resolve a single or multi-respondent string into deduplicated entity names.

    Protects internal punctuation/connectors in canonical department names
    (e.g., 'Ministry of Environment, Forest and Climate Change',
    'Health & Family Welfare', 'Water Supply & Sewerage Board'), preserves
    district/state jurisdiction qualifiers on generic bodies, and keeps
    unmatched respondents intact with `ambiguity_flag=True`.
    """
    if not raw_entity or not raw_entity.strip():
        return [], True

    working = _strip_leading_noise(raw_entity.strip())
    if not working:
        return [], True

    masked, tokens = _mask_spans(working)
    parts = _SEPARATOR_SPLIT_RE.split(masked)

    # Reconstruct segments as (segment_text, separator_before_next)
    segments: list[str] = []
    separators: list[str] = []
    for idx, part in enumerate(parts):
        if idx % 2 == 0:
            segments.append(part)
        else:
            separators.append(part.strip().lower())

    resolved_list: list[str] = []
    any_ambiguous = False
    seen: set[str] = set()

    idx = 0
    while idx < len(segments):
        seg = segments[idx].strip()
        if not seg:
            idx += 1
            continue

        seg_results = _resolve_segment(seg, tokens)
        if not seg_results:
            idx += 1
            continue

        # Absorb trailing ', <Place>' qualifier attached to a matched entity
        if (
            len(seg_results) == 1
            and not seg_results[0][1]
            and idx < len(separators)
            and separators[idx] == ","
            and idx + 1 < len(segments)
        ):
            next_seg = _restore_placeholders(segments[idx + 1], tokens).strip()
            if _is_bare_place_qualifier(next_seg):
                place = next_seg.strip(".,;: ")
                resolved_name = seg_results[0][0]
                if resolved_name in _JURISDICTION_PRESERVING_CANONICALS:
                    seg_results = [(f"{resolved_name}, {place}", False)]
                idx += 1

        for resolved_name, is_amb in seg_results:
            if is_amb:
                any_ambiguous = True
            if resolved_name not in seen:
                seen.add(resolved_name)
                resolved_list.append(resolved_name)
        idx += 1

    if not resolved_list:
        return [], True

    return resolved_list, any_ambiguous


def resolve_entity(raw_entity: Optional[str]) -> Tuple[Optional[str], bool]:
    """Backwards-compatible single-string wrapper over `resolve_entities`."""
    entities, ambiguous = resolve_entities(raw_entity)
    return (", ".join(entities) if entities else None, ambiguous)
