from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from db.models_sql import (
    ActionPlan,
    Case,
    ComplianceStatus,
    Directive,
    DirectiveFieldConfidence,
    DirectiveReviewStatus,
)
from normalization.date_standardizer import parse_iso_date
from services.action_plan_service import generate_action_plans_for_case

MAX_CASE_NUMBER_RETRIES = 5


def _unique_case_number(raw_case_number: Optional[str], db: Session, allow_suffix: bool = True) -> str:
    base = (raw_case_number or "").strip() or f"CASE-{uuid.uuid4().hex[:8].upper()}"
    exists = db.query(Case.id).filter(Case.case_number == base).first()
    if not exists:
        return base
    if not allow_suffix:
        raise ValueError(f"Case '{base}' already exists.")
    counter = 2
    while db.query(Case.id).filter(Case.case_number == f"{base}-{counter}").first():
        counter += 1
    return f"{base}-{counter}"


def _build_plan_lookup(plans: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    plans_by_code: dict[str, dict[str, Any]] = {}
    for plan in plans:
        if not isinstance(plan, dict):
            continue
        code = str(plan.get("directive_code") or "").strip()
        if code and code not in plans_by_code:
            plans_by_code[code] = plan
    return plans_by_code


def _resolve_plan_for_directive(
    directive_code: str,
    idx: int,
    plans: list[dict[str, Any]],
    plans_by_code: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    if directive_code in plans_by_code:
        return plans_by_code[directive_code]
    if idx < len(plans) and isinstance(plans[idx], dict):
        if not str(plans[idx].get("directive_code") or "").strip():
            return plans[idx]
    return {}


def save_case_to_db(
    normalized_data: dict[str, Any],
    db: Session,
    action_plans: Optional[list[dict[str, Any]]] = None,
    allow_duplicate_suffix: bool = True,
) -> Case:
    """Persist a normalized case, directives, confidence scores, and action plans atomically.

    Action plans are generated *outside* the DB transaction so long-running LLM
    calls never hold database locks or open transactions.
    """
    valid_directives = [
        d for d in (normalized_data.get("directives") or [])
        if (d.get("directive_text") or "").strip()
    ]
    plans = action_plans if action_plans is not None else generate_action_plans_for_case(
        {**normalized_data, "directives": valid_directives}
    )
    plans_by_code = _build_plan_lookup(plans)
    in_outer_tx = db.in_transaction()

    try:
        case: Optional[Case] = None
        for attempt in range(1, MAX_CASE_NUMBER_RETRIES + 1):
            case_number = _unique_case_number(
                normalized_data.get("case_id"),
                db,
                allow_suffix=allow_duplicate_suffix,
            )
            candidate = Case(
                case_number=case_number,
                court_name=normalized_data.get("court"),
                date_of_order=parse_iso_date(normalized_data.get("date_of_order")),
                pdf_path=normalized_data.get("pdf_path"),
                pdf_filename=normalized_data.get("pdf_filename"),
                pdf_sha256=normalized_data.get("pdf_sha256"),
                page_count=normalized_data.get("page_count"),
                truncated=bool(normalized_data.get("truncated", False)),
                source=normalized_data.get("source") or "upload",
                status="pending_review",
            )
            try:
                with db.begin_nested():
                    db.add(candidate)
                    db.flush()
                case = candidate
                break
            except IntegrityError:
                if not allow_duplicate_suffix or attempt == MAX_CASE_NUMBER_RETRIES:
                    raise
                if not in_outer_tx:
                    db.rollback()

        assert case is not None

        for idx, d in enumerate(valid_directives):
            confidence = d.get("confidence") if isinstance(d.get("confidence"), dict) else {}
            overall_score = confidence.get("overall")
            if isinstance(overall_score, bool) or not isinstance(overall_score, (int, float)):
                overall_score = None

            directive_code = (d.get("directive_code") or "").strip() or f"DIR-{idx + 1}"
            raw_entities = d.get("responsible_entities")
            responsible_entities = (
                [str(ent).strip() for ent in raw_entities if str(ent).strip()]
                if isinstance(raw_entities, list)
                else None
            )

            directive = Directive(
                case_id=case.id,
                directive_code=directive_code,
                directive_text=d["directive_text"].strip(),
                responsible_entity=d.get("responsible_entity"),
                responsible_entity_raw=d.get("responsible_entity_raw"),
                responsible_entities=responsible_entities,
                directive_kind=d.get("directive_kind"),
                deadline=parse_iso_date(d.get("deadline_resolved")),
                deadline_raw=d.get("deadline_raw"),
                deadline_anchor=d.get("deadline_anchor"),
                appeal_flag=bool(d.get("appeal_flag", False)),
                ambiguity_flag=bool(d.get("ambiguity_flag", False)),
                ambiguity_reason=d.get("ambiguity_reason"),
                directive_confidence_score=float(overall_score) if overall_score is not None else None,
                source_page=d.get("source_page"),
                source_quote=d.get("source_quote"),
                grounding_status=d.get("grounding_status"),
                grounding_note=d.get("grounding_note"),
                status=DirectiveReviewStatus.PENDING,
            )
            db.add(directive)
            db.flush()

            for field_name, score in confidence.items():
                if isinstance(score, bool) or not isinstance(score, (int, float)):
                    continue
                db.add(
                    DirectiveFieldConfidence(
                        directive_id=directive.id,
                        field_name=str(field_name),
                        confidence_score=max(0.0, min(1.0, float(score))),
                    )
                )

            plan = _resolve_plan_for_directive(directive_code, idx, plans, plans_by_code)
            db.add(
                ActionPlan(
                    directive_id=directive.id,
                    action=plan.get("action"),
                    department=plan.get("department") or directive.responsible_entity,
                    timeline_days=plan.get("timeline_days"),
                    nature=plan.get("nature") or "administrative",
                    appeal_consideration=plan.get("appeal_consideration") or "No active appeal",
                    compliance_steps=plan.get("compliance_steps") or [],
                    generation_source=plan.get("generation_source") or "fallback",
                    model_used=plan.get("model_used"),
                    tokens_in=int(plan.get("tokens_in") or 0),
                    tokens_out=int(plan.get("tokens_out") or 0),
                    generation_time_seconds=float(plan.get("generation_time_seconds") or 0.0),
                    status=ComplianceStatus.PENDING_REVIEW.value,
                )
            )

        db.commit()
        db.refresh(case)
        return case
    except Exception:
        db.rollback()
        raise
