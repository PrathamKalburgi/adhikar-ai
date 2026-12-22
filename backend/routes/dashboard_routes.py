from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session, joinedload

from db.database import get_db
from db.models_sql import Case, ComplianceStatus, Directive, DirectiveReviewStatus
from services.status_service import (
    InvalidTransitionError,
    NotFoundError,
    ValidationInputError,
    update_compliance_status as apply_compliance_status,
)

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])

UrgencyLevel = Literal["overdue", "critical", "upcoming", "on_track", "frozen", "none"]


def _compute_urgency(
    deadline: Optional[date],
    appeal_flag: bool,
    compliance_status: str,
    today: Optional[date] = None,
) -> tuple[Optional[int], UrgencyLevel, str]:
    """Compute true deadline urgency, strictly decoupled from AI confidence."""
    ref = today or date.today()
    days_left = (deadline - ref).days if deadline is not None else None

    if appeal_flag:
        return days_left, "frozen", "Frozen (Appeal)"

    if compliance_status == ComplianceStatus.COMPLIED.value:
        return days_left, "on_track", "Complied"

    if days_left is None:
        return None, "none", "No deadline"

    if days_left < 0:
        overdue_days = abs(days_left)
        return days_left, "overdue", f"Overdue by {overdue_days}d"

    if days_left == 0:
        return 0, "critical", "Due today"

    if days_left <= 3:
        return days_left, "critical", f"{days_left}d left"

    if days_left <= 7:
        return days_left, "upcoming", f"{days_left}d left"

    return days_left, "on_track", f"{days_left}d left"


@router.get("")
def get_dashboard(
    search: Optional[str] = Query(None, description="Search case number, court, dept, or text"),
    court: Optional[str] = Query(None, description="Filter by exact court name"),
    department: Optional[str] = Query(None, description="Filter by department substring"),
    status: Optional[str] = Query(
        None,
        description="Filter by compliance status: verified|in_progress|complied|overdue",
    ),
    urgency: Optional[str] = Query(
        None,
        description="Filter by deadline urgency: overdue|critical|upcoming|on_track|frozen|none",
    ),
    sort_by: Literal["days_left", "case_number", "confidence_score"] = Query("days_left"),
    sort_dir: Literal["asc", "desc"] = Query("asc"),
    db: Session = Depends(get_db),
):
    """Return ONLY human-verified directives for the Trusted Compliance Dashboard."""
    today = date.today()

    # Strict HITL trust gate: unverified and rejected directives NEVER appear here.
    verified_directives = (
        db.query(Directive)
        .options(
            joinedload(Directive.case),
            joinedload(Directive.action_plan),
        )
        .filter(Directive.status == DirectiveReviewStatus.VERIFIED)
        .all()
    )

    all_rows: list[dict] = []
    courts_set: set[str] = set()
    departments_set: set[str] = set()

    for d in verified_directives:
        ap_status = d.action_plan.status if d.action_plan else ComplianceStatus.VERIFIED.value
        court_name = d.case.court_name if d.case else None
        if court_name:
            courts_set.add(court_name)
        if d.responsible_entity:
            departments_set.add(d.responsible_entity)

        days_left, urgency_level, days_left_label = _compute_urgency(
            deadline=d.deadline,
            appeal_flag=bool(d.appeal_flag),
            compliance_status=ap_status,
            today=today,
        )

        # Effective status highlights overdue items without mutating stored DB state
        effective_status = (
            ComplianceStatus.OVERDUE.value
            if (
                ap_status in (ComplianceStatus.VERIFIED.value, ComplianceStatus.IN_PROGRESS.value)
                and not d.appeal_flag
                and days_left is not None
                and days_left < 0
            )
            else ap_status
        )

        full_text = d.directive_text or ""
        summary_text = full_text[:140] + ("..." if len(full_text) > 140 else "")

        all_rows.append(
            {
                "id": d.id,
                "directive_code": d.directive_code or f"DIR-{d.id}",
                "case_id": d.case_id,
                "case_number": d.case.case_number if d.case else "Unknown",
                "court": court_name or "Unknown Court",
                "directive_summary": summary_text,
                "directive_text": full_text,
                "department": d.responsible_entity,
                "deadline": d.deadline.isoformat() if d.deadline else None,
                "deadline_raw": d.deadline_raw,
                "days_left": days_left,
                "days_left_label": days_left_label,
                "urgency": urgency_level,
                "status": ap_status,
                "effective_status": effective_status,
                "appeal_flag": bool(d.appeal_flag),
                "confidence_score": d.directive_confidence_score,
                "source_page": d.source_page,
                "action_summary": d.action_plan.action if d.action_plan else None,
                "nature": d.action_plan.nature if d.action_plan else None,
            }
        )

    # Summary KPIs computed across ALL verified directives (unaffected by filters)
    total_verified = len(all_rows)
    overdue_count = sum(1 for r in all_rows if r["urgency"] == "overdue")
    critical_count = sum(1 for r in all_rows if r["urgency"] == "critical")
    upcoming_count = sum(1 for r in all_rows if r["urgency"] == "upcoming")
    frozen_count = sum(1 for r in all_rows if r["urgency"] == "frozen")
    complied_count = sum(1 for r in all_rows if r["status"] == ComplianceStatus.COMPLIED.value)
    compliance_rate = round((complied_count / total_verified) * 100) if total_verified else 0

    pending_cases = (
        db.query(Case.id)
        .filter(Case.status.in_(["pending_review", "partially_reviewed"]))
        .order_by(Case.created_at.desc(), Case.id.desc())
        .all()
    )

    # Apply filters
    rows = list(all_rows)
    if search and search.strip():
        q = search.strip().lower()
        rows = [
            r for r in rows
            if q in (r["case_number"] or "").lower()
            or q in (r["court"] or "").lower()
            or q in (r["department"] or "").lower()
            or q in (r["directive_text"] or "").lower()
            or q in (r["directive_code"] or "").lower()
        ]
    if court and court != "all":
        rows = [r for r in rows if r["court"] == court]
    if department and department != "all":
        dep_q = department.lower()
        rows = [r for r in rows if dep_q in (r["department"] or "").lower()]
    if status and status != "all":
        rows = [r for r in rows if r["status"] == status or r["effective_status"] == status]
    if urgency and urgency != "all":
        rows = [r for r in rows if r["urgency"] == urgency]

    # Deterministic sorting (missing deadlines always sort last in asc order)
    reverse = sort_dir == "desc"
    if sort_by == "days_left":
        rows.sort(
            key=lambda r: (
                r["urgency"] == "frozen",
                r["days_left"] is None,
                r["days_left"] if r["days_left"] is not None else 0,
            ),
            reverse=reverse,
        )
    elif sort_by == "case_number":
        rows.sort(key=lambda r: (r["case_number"] or "").lower(), reverse=reverse)
    elif sort_by == "confidence_score":
        rows.sort(
            key=lambda r: (r["confidence_score"] is None, r["confidence_score"] or 0.0),
            reverse=reverse,
        )

    return {
        "total": len(rows),
        "directives": rows,
        "facets": {
            "courts": sorted(courts_set),
            "departments": sorted(departments_set),
        },
        "summary": {
            "total": total_verified,
            "overdue": overdue_count,
            "critical": critical_count,
            "upcoming": upcoming_count,
            "frozen": frozen_count,
            "complied": complied_count,
            "compliance_rate": compliance_rate,
            "pending_review_cases": len(pending_cases),
            "next_pending_case_id": pending_cases[0][0] if pending_cases else None,
        },
    }


class StatusUpdateRequest(BaseModel):
    status: str
    reviewer_id: Optional[str] = "officer"


@router.patch("/{directive_id}/status")
def update_compliance_status(
    directive_id: int,
    body: StatusUpdateRequest,
    db: Session = Depends(get_db),
):
    """Update compliance tracking status for a human-verified directive."""
    try:
        directive = apply_compliance_status(
            directive_id=directive_id,
            new_status=body.status,
            reviewer_id=body.reviewer_id or "officer",
            db=db,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvalidTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValidationInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {
        "message": f"Status updated to '{body.status}'",
        "directive_id": directive.id,
        "status": directive.action_plan.status if directive.action_plan else body.status,
    }
