from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any, Literal, Optional

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from core.config import get_settings
from normalization.date_standardizer import parse_iso_date
from services.extraction_service import (
    _extract_usage_tokens,
    build_model_chain,
    is_fallback_worthy_error,
    resolve_thinking_level,
)

logger = logging.getLogger(__name__)

VALID_NATURES = ("administrative", "legislative", "infrastructural")
FROZEN_APPEAL_TEXT = "FROZEN — Directive under appeal. No action until appeal resolved."

SYSTEM_PROMPT = """
You are a government legal compliance planning engine.
Convert a single court directive into a concise, immediately executable operational compliance plan.

Rules:
- Return ONLY valid JSON matching the requested schema.
- Do NOT invent departments, deadlines, statutory sections, or obligations not supported by the directive.
- Keep `action` concise and operational (1 sentence).
- `compliance_steps` MUST contain exactly 3 concrete, ordered steps assigned to the department.
- `nature` MUST be one of: administrative, legislative, infrastructural.
- `timeline_days` must match the provided deterministic timeline (or null if none was provided).
""".strip()


class ActionPlanSchema(BaseModel):
    action: str
    department: str
    timeline_days: Optional[int] = Field(default=None, ge=0)
    nature: Literal["administrative", "legislative", "infrastructural"] = "administrative"
    appeal_consideration: str = "No active appeal"
    compliance_steps: list[str] = Field(default_factory=list)


def compute_appeal_consideration(appeal_flag: bool, existing: Optional[str] = None) -> str:
    if appeal_flag:
        return FROZEN_APPEAL_TEXT
    if existing and existing != FROZEN_APPEAL_TEXT:
        return existing.strip()
    return "No active appeal"


def compute_timeline_days(
    deadline_iso: Optional[str],
    reference_date: Optional[date] = None,
) -> Optional[int]:
    """Compute days remaining from reference_date (or today) to deadline.

    Returns None when no deadline exists; returns 0 when already overdue.
    """
    target = parse_iso_date(deadline_iso)
    if target is None:
        return None
    base = reference_date or date.today()
    return max(0, (target - base).days)


def _validate_action_plan(
    plan_data: dict[str, Any],
    default_dept: Optional[str],
    default_timeline: Optional[int],
    appeal_flag: bool,
    duration: float,
    tokens_in: int = 0,
    tokens_out: int = 0,
) -> dict[str, Any]:
    timeline = default_timeline
    raw_timeline = plan_data.get("timeline_days")
    if timeline is None and raw_timeline is not None and not isinstance(raw_timeline, bool):
        try:
            candidate = int(raw_timeline)
            timeline = candidate if candidate >= 0 else None
        except (ValueError, TypeError):
            timeline = None

    nature = str(plan_data.get("nature") or "administrative").lower().strip()
    if nature not in VALID_NATURES:
        nature = "administrative"

    steps_raw = plan_data.get("compliance_steps") or []
    if not isinstance(steps_raw, list):
        steps_raw = []
    steps = [str(step).strip() for step in steps_raw if str(step).strip()][:3]
    while len(steps) < 3:
        steps.append(f"Step {len(steps) + 1}: Complete required departmental compliance verification")

    return {
        "action": str(plan_data.get("action") or "Review directive compliance requirements.").strip(),
        "department": str(plan_data.get("department") or default_dept or "Unassigned Department").strip(),
        "timeline_days": timeline,
        "nature": nature,
        "appeal_consideration": compute_appeal_consideration(
            appeal_flag,
            plan_data.get("appeal_consideration"),
        ),
        "compliance_steps": steps,
        "generation_source": "llm",
        "generation_time_seconds": duration,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
    }


def _get_fallback_plan(
    department: Optional[str],
    timeline_days: Optional[int],
    appeal_flag: bool,
) -> dict[str, Any]:
    return {
        "action": "Review court directive and execute departmental compliance steps.",
        "department": (department or "Unassigned Department").strip(),
        "timeline_days": timeline_days,
        "nature": "administrative",
        "appeal_consideration": compute_appeal_consideration(appeal_flag),
        "compliance_steps": [
            "Step 1: Verify directive text and scope against the source court order",
            "Step 2: Assign a responsible nodal officer within the department",
            "Step 3: Execute action and upload compliance confirmation before deadline",
        ],
        "generation_source": "fallback",
        "generation_time_seconds": 0.0,
        "tokens_in": 0,
        "tokens_out": 0,
    }


def generate_action_plan(
    directive_text: str,
    department: Optional[str],
    appeal_flag: bool,
    timeline_days: Optional[int] = None,
    client: Optional[genai.Client] = None,
) -> dict[str, Any]:
    """Generate an operational compliance plan via fast free-tier Gemini chain."""
    settings = get_settings()
    if not settings.gemini_api_key:
        logger.warning("GEMINI_API_KEY not set; using deterministic fallback action plan.")
        return _get_fallback_plan(department, timeline_days, appeal_flag)

    timeline_label = f"{timeline_days} days" if timeline_days is not None else "Not specified"
    prompt = (
        f'Directive: "{directive_text}"\n'
        f'Target Department: "{department or "Unknown"}"\n'
        f"Deterministic Timeline: {timeline_label}\n"
        f"Under Appeal / Stay: {appeal_flag}"
    )

    api_client = client or genai.Client(api_key=settings.gemini_api_key)
    # Prefer fast Flash-Lite first, falling back upward only if unavailable/rate-limited.
    model_chain = build_model_chain(
        settings.gemini_plan_model,
        [*reversed(settings.gemini_fallback_models_list), settings.gemini_model],
    )

    for model_name in model_chain:
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_json_schema=ActionPlanSchema.model_json_schema(),
            thinking_config=types.ThinkingConfig(
                thinking_level=resolve_thinking_level(
                    settings.gemini_plan_thinking_level,
                    model_name=model_name,
                )
            ),
        )
        for attempt in range(1, 3):
            try:
                start = time.perf_counter()
                response = api_client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=config,
                )
                duration = round(time.perf_counter() - start, 2)
                parsed = ActionPlanSchema.model_validate_json(response.text or "{}")
                tokens_in, tokens_out = _extract_usage_tokens(response)
                return _validate_action_plan(
                    plan_data=parsed.model_dump(),
                    default_dept=department,
                    default_timeline=timeline_days,
                    appeal_flag=appeal_flag,
                    duration=duration,
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                )
            except Exception as exc:
                logger.warning(
                    "Action plan attempt %d/2 failed on %s for '%s...': %s",
                    attempt,
                    model_name,
                    directive_text[:80],
                    exc,
                )
                if is_fallback_worthy_error(exc) and model_name != model_chain[-1]:
                    break
                if attempt < 2:
                    time.sleep(1)

    return _get_fallback_plan(department, timeline_days, appeal_flag)


def generate_action_plans_for_case(normalized_data: dict[str, Any]) -> list[dict[str, Any]]:
    """Generate all action plans concurrently *before* opening a DB write transaction."""
    settings = get_settings()
    order_date = parse_iso_date(normalized_data.get("date_of_order"))
    tasks: list[tuple[str, Optional[str], bool, Optional[int]]] = []

    for d in normalized_data.get("directives") or []:
        text = (d.get("directive_text") or "").strip()
        if not text:
            continue
        timeline_days = compute_timeline_days(d.get("deadline_resolved"), reference_date=order_date)
        tasks.append(
            (
                text,
                d.get("responsible_entity"),
                bool(d.get("appeal_flag", False)),
                timeline_days,
            )
        )

    if not tasks:
        return []

    if not settings.gemini_api_key or len(tasks) == 1:
        return [
            generate_action_plan(text, dept, appeal, timeline)
            for text, dept, appeal, timeline in tasks
        ]

    client = genai.Client(api_key=settings.gemini_api_key)
    max_workers = max(1, min(settings.action_plan_max_workers, len(tasks)))
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [
            executor.submit(generate_action_plan, text, dept, appeal, timeline, client)
            for text, dept, appeal, timeline in tasks
        ]
        return [future.result() for future in futures]
