from __future__ import annotations

import uuid
from typing import Any, Optional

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

    try:
        case_number = _unique_case_number(
            normalized_data.get("case_id"),
            db,
            allow_suffix=allow_duplicate_suffix,
        )
        case = Case(
            case_number=case_number,
            court_name=normalized_data.get("court"),
            date_of_order=parse_iso_date(normalized_data.get("date_of_order")),
            pdf_path=normalized_data.get("pdf_path"),
            pdf_filename=normalized_data.get("pdf_filename"),
            page_count=normalized_data.get("page_count"),
            source=normalized_data.get("source") or "upload",
            status="pending_review",
        )
        db.add(case)
        db.flush()

        for idx, d in enumerate(valid_directives):
            confidence = d.get("confidence") if isinstance(d.get("confidence"), dict) else {}
            overall_score = confidence.get("overall")
            if isinstance(overall_score, bool) or not isinstance(overall_score, (int, float)):
                overall_score = None

            directive = Directive(
                case_id=case.id,
                directive_code=d.get("directive_code") or f"DIR-{idx + 1}",
                directive_text=d["directive_text"].strip(),
                responsible_entity=d.get("responsible_entity"),
                responsible_entity_raw=d.get("responsible_entity_raw"),
                deadline=parse_iso_date(d.get("deadline_resolved")),
                deadline_raw=d.get("deadline_raw"),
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

            plan = plans[idx] if idx < len(plans) else {}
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
