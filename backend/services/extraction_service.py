from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import pymupdf
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from core.config import get_settings

logger = logging.getLogger(__name__)

MAX_RETRIES = 3

SYSTEM_PROMPT = """
You are a precision legal document extraction engine specialized in Indian High Court and Supreme Court orders and judgments.
Read the entire judgment carefully — especially the operative portion, final orders, and "DIRECTIONS" / "ORDER" paragraphs near the end — and extract core case metadata plus every actionable compliance directive directed at a government department, statutory body, court registry, municipal authority, or public official.

Strict Rules:
- Return ONLY valid JSON matching the requested schema.
- Do NOT invent directives, responsible authorities, deadlines, or legal obligations not present in the document.
- Preserve `deadline_raw` verbatim from the text (e.g. "within four weeks", "on or before 30.06.2025", "forthwith"). If no deadline is stated, set null.
- Leave `deadline_resolved` as null; deterministic normalization resolves ISO dates.
- Set `source_page` to the exact 1-based page number (`--- PAGE N ---` marker for text input, or actual PDF page number for scanned input).
- Set `source_quote` to a short verbatim excerpt (80 to 220 characters) copied directly from that page so deterministic verification can highlight it inside the PDF.
- Set `appeal_flag` to true ONLY if the judgment explicitly notes an active appeal, interim stay, or suspension freezing that directive.
- Set `ambiguity_flag` to true and explain concisely in `ambiguity_reason` whenever the responsible authority, deadline, or scope is unclear or conditional.
- Provide honest calibrated confidence scores between 0.0 and 1.0 for every field.
""".strip()


class PDFParseError(ValueError):
    """Raised when a PDF cannot be opened or is encrypted/empty."""


class ExtractionConfigError(RuntimeError):
    """Raised when Gemini API credentials are not configured."""


class ExtractionError(RuntimeError):
    """Raised when Gemini extraction fails after retries."""


class FieldConfidenceSchema(BaseModel):
    directive_text: float = Field(ge=0.0, le=1.0)
    responsible_entity: float = Field(ge=0.0, le=1.0)
    deadline: float = Field(ge=0.0, le=1.0)
    overall: float = Field(ge=0.0, le=1.0)


class ExtractedDirectiveSchema(BaseModel):
    directive_text: str
    responsible_entity: Optional[str] = None
    deadline_raw: Optional[str] = None
    deadline_resolved: Optional[str] = None
    appeal_flag: bool = False
    ambiguity_flag: bool = False
    ambiguity_reason: Optional[str] = None
    source_page: Optional[int] = Field(default=None, ge=1)
    source_quote: Optional[str] = None
    confidence: FieldConfidenceSchema


class ExtractionResultSchema(BaseModel):
    case_id: Optional[str] = None
    court: Optional[str] = None
    date_of_order: Optional[str] = None
    directives: list[ExtractedDirectiveSchema] = Field(default_factory=list)


@dataclass
class PdfInspectionPayload:
    text: str
    pages_text: list[str]
    page_count: int
    pages_extracted: int
    truncated: bool
    char_count: int
    is_scanned: bool


def resolve_thinking_level(
    raw_level: Optional[str],
    model_name: Optional[str] = None,
) -> types.ThinkingLevel:
    """Map an env string to a ThinkingLevel valid for the target Gemini model.

    - `gemini-helium`: MINIMAL, LOW, MEDIUM, HIGH, XHIGH
    - `gemini-4-hydrogen`: LOW, MEDIUM, HIGH, XHIGH (no MINIMAL)
    - `gemini-3.8-flash` / `gemini-3.6-flash`: LOW, MEDIUM, HIGH (no MINIMAL or XHIGH)
    - `gemini-3.5-flash-lite`: MINIMAL, LOW, MEDIUM, HIGH (no XHIGH)
    """
    normalized = (raw_level or "LOW").strip().upper()
    mapping = {
        "MINIMAL": types.ThinkingLevel.MINIMAL,
        "LOW": types.ThinkingLevel.LOW,
        "MEDIUM": types.ThinkingLevel.MEDIUM,
        "HIGH": types.ThinkingLevel.HIGH,
        "XHIGH": types.ThinkingLevel.XHIGH,
    }
    level = mapping.get(normalized, types.ThinkingLevel.LOW)
    model_lc = (model_name or "").lower()

    supports_minimal = ("helium" in model_lc) or ("flash-lite" in model_lc) or not model_lc
    supports_xhigh = ("helium" in model_lc) or ("hydrogen" in model_lc)

    if level == types.ThinkingLevel.MINIMAL and not supports_minimal:
        return types.ThinkingLevel.LOW
    if level == types.ThinkingLevel.XHIGH and not supports_xhigh:
        return types.ThinkingLevel.HIGH
    return level


def build_model_chain(primary: str, fallbacks: list[str]) -> list[str]:
    """Deduplicated ordered list of models to try (primary first, then fallbacks)."""
    chain: list[str] = []
    for candidate in [primary, *fallbacks]:
        name = (candidate or "").strip()
        if name and name not in chain:
            chain.append(name)
    return chain


def is_fallback_worthy_error(exc: Exception) -> bool:
    """Return True when an error warrants immediately trying the next free-tier model."""
    status_code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if status_code in (404, 429, 500, 502, 503, 504):
        return True
    msg = str(exc).lower()
    return any(
        token in msg
        for token in (
            "resource_exhausted",
            "quota",
            "rate limit",
            "429",
            "not found",
            "404",
            "unavailable",
            "overloaded",
            "503",
            "not supported",
        )
    )


def _extract_usage_tokens(response: Any) -> tuple[int, int]:
    usage = getattr(response, "usage_metadata", None)
    if usage is None:
        return 0, 0
    tokens_in = int(getattr(usage, "prompt_token_count", 0) or 0)
    tokens_out = int(getattr(usage, "candidates_token_count", 0) or 0)
    return tokens_in, tokens_out


def inspect_pdf_pages(pdf_path: str) -> int:
    """Open a PDF with PyMuPDF and return its verified page count."""
    try:
        doc = pymupdf.open(pdf_path)
        try:
            if doc.is_encrypted:
                raise PDFParseError("Password-protected or encrypted PDFs are not supported.")
            count = len(doc)
            if count < 1:
                raise PDFParseError("PDF contains zero pages.")
            return count
        finally:
            doc.close()
    except PDFParseError:
        raise
    except Exception as exc:
        raise PDFParseError(f"Failed to parse PDF: {exc}") from exc


def inspect_pdf(
    pdf_path: str,
    max_pages: Optional[int] = None,
    max_chars: Optional[int] = None,
) -> PdfInspectionPayload:
    """Extract per-page text and detect whether a PDF is scanned/image-only."""
    settings = get_settings()
    page_limit = max_pages or settings.max_pdf_pages
    char_limit = max_chars or settings.max_extraction_chars

    try:
        doc = pymupdf.open(pdf_path)
    except Exception as exc:
        logger.error("PyMuPDF failed to open %s: %s", pdf_path, exc)
        raise PDFParseError(f"Failed to parse PDF: {exc}") from exc

    try:
        if doc.is_encrypted:
            raise PDFParseError("Password-protected or encrypted PDFs are not supported.")

        total_pages = len(doc)
        if total_pages < 1:
            raise PDFParseError("PDF contains zero pages.")

        pages_text: list[str] = []
        chunks: list[str] = []
        used_chars = 0
        pages_extracted = 0
        truncated = total_pages > page_limit

        for page_index in range(min(total_pages, page_limit)):
            page_text = doc[page_index].get_text("text") or ""
            pages_text.append(page_text)
            chunk = f"\n\n--- PAGE {page_index + 1} ---\n\n{page_text}"
            if used_chars + len(chunk) > char_limit and pages_extracted > 0:
                truncated = True
                break
            chunks.append(chunk)
            used_chars += len(chunk)
            pages_extracted += 1

        full_text = "".join(chunks).strip()
        non_whitespace = len("".join(full_text.split()))
        is_scanned = non_whitespace < 40

        if truncated and not is_scanned:
            logger.warning(
                "PDF %s truncated: extracted %d/%d pages (%d chars, limit=%d).",
                pdf_path,
                pages_extracted,
                total_pages,
                used_chars,
                char_limit,
            )

        return PdfInspectionPayload(
            text=full_text[:char_limit],
            pages_text=pages_text,
            page_count=total_pages,
            pages_extracted=pages_extracted,
            truncated=truncated,
            char_count=len(full_text),
            is_scanned=is_scanned,
        )
    finally:
        doc.close()


def extract_text_from_pdf(
    pdf_path: str,
    max_pages: Optional[int] = None,
    max_chars: Optional[int] = None,
) -> PdfInspectionPayload:
    """Backwards-compatible helper returning PdfInspectionPayload."""
    return inspect_pdf(pdf_path, max_pages=max_pages, max_chars=max_chars)


def _get_genai_client() -> genai.Client:
    settings = get_settings()
    if not settings.gemini_api_key:
        raise ExtractionConfigError(
            "GEMINI_API_KEY is not configured. Add it to backend/.env to run extraction."
        )
    return genai.Client(api_key=settings.gemini_api_key)


def run_extraction(
    pdf_path: str,
    inspection: Optional[PdfInspectionPayload] = None,
) -> dict[str, Any]:
    """Extract structured case metadata and directives using Gemini Helium (free-tier chain).

    - Uses `response_json_schema` + `thinking_config` (no deprecated `temperature`).
    - Automatically falls back across `gemini_fallback_models` on 429/404/503 errors.
    - Automatically switches to native PDF multimodal input for scanned PDFs.
    - Returns token usage, actual `model_used`, extraction mode, and per-page text for grounding.
    """
    settings = get_settings()
    payload = inspection or inspect_pdf(pdf_path)
    client = _get_genai_client()

    if payload.is_scanned:
        extraction_mode = "native_pdf"
        pdf_bytes = Path(pdf_path).read_bytes()
        contents: Any = [
            types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
            (
                f"This PDF ({payload.page_count} pages) appears scanned or image-based. "
                "Read every page visually and extract the structured case details and "
                "all compliance directives."
            ),
        ]
    else:
        extraction_mode = "text"
        trunc_note = (
            f" (Note: truncated to first {payload.pages_extracted} pages due to size limit.)"
            if payload.truncated
            else ""
        )
        contents = (
            f"Extract the structured case details and all compliance directives from this "
            f"court judgment ({payload.pages_extracted} of {payload.page_count} pages){trunc_note}:\n\n"
            f"{payload.text}"
        )

    model_chain = build_model_chain(settings.gemini_model, settings.gemini_fallback_models_list)
    last_error: Optional[Exception] = None

    for model_name in model_chain:
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_json_schema=ExtractionResultSchema.model_json_schema(),
            thinking_config=types.ThinkingConfig(
                thinking_level=resolve_thinking_level(
                    settings.gemini_extraction_thinking_level,
                    model_name=model_name,
                )
            ),
        )

        for attempt in range(1, MAX_RETRIES + 1):
            try:
                start = time.perf_counter()
                response = client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=config,
                )
                elapsed = round(time.perf_counter() - start, 2)
                raw_text = response.text or ""
                parsed = ExtractionResultSchema.model_validate_json(raw_text)
                tokens_in, tokens_out = _extract_usage_tokens(response)

                data = parsed.model_dump()
                data["pdf_path"] = pdf_path
                data["page_count"] = payload.page_count
                data["pages_text"] = payload.pages_text
                data["truncated"] = payload.truncated
                data["extraction_mode"] = extraction_mode
                data["model_used"] = model_name
                data["tokens_in"] = tokens_in
                data["tokens_out"] = tokens_out
                data["extraction_seconds"] = elapsed
                return data
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "Extraction attempt %d/%d failed on %s: %s",
                    attempt,
                    MAX_RETRIES,
                    model_name,
                    exc,
                )
                if is_fallback_worthy_error(exc) and model_name != model_chain[-1]:
                    logger.info("Switching extraction fallback from %s to next model.", model_name)
                    break
                if attempt < MAX_RETRIES:
                    time.sleep(2 ** (attempt - 1))

    raise ExtractionError(
        f"Extraction failed across models {model_chain}: {last_error}"
    )
