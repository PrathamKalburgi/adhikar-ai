from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session, joinedload

from db.database import get_db
from db.models_sql import Case, Directive, DirectiveReviewStatus, ReviewLog
from routes.cases_routes import _resolve_safe_pdf_path
from services.status_service import (
    NotFoundError,
    ValidationInputError,
    approve_directive,
    reject_directive,
    reset_directive,
)

router = APIRouter(prefix="/api/review", tags=["review"])


class ApproveRequest(BaseModel):
    reviewer_id: Optional[str] = "reviewer"


class EditApproveRequest(BaseModel):
    reviewer_id: Optional[str] = "reviewer"
    corrected_value: dict[str, Any]


class RejectRequest(BaseModel):
    reviewer_id: Optional[str] = "reviewer"
    rejection_reason: str


class ResetRequest(BaseModel):
    reviewer_id: Optional[str] = "reviewer"


def _status_str(value: Any) -> str:
    return value.value if hasattr(value, "value") else str(value)


def _serialize_log(log: ReviewLog) -> dict[str, Any]:
    return {
        "id": log.id,
        "directive_id": log.directive_id,
        "reviewer_id": log.reviewer_id,
        "action": log.action,
        "original_value": log.original_value,
        "corrected_value": log.corrected_value,
        "rejection_reason": log.rejection_reason,
        "timestamp": log.timestamp.isoformat() if log.timestamp else None,
    }


def _serialize_directive(d: Directive) -> dict[str, Any]:
    confidence_fields = {
        fc.field_name: fc.confidence_score
        for fc in (d.confidence_fields or [])
    }
    return {
        "id": d.id,
        "directive_code": d.directive_code or f"DIR-{d.id}",
        "directive_text": d.directive_text,
        "responsible_entity": d.responsible_entity,
        "responsible_entity_raw": d.responsible_entity_raw,
        "responsible_entities": d.responsible_entities if d.responsible_entities is not None else [],
        "directive_kind": d.directive_kind,
        "deadline": d.deadline.isoformat() if d.deadline else None,
        "deadline_raw": d.deadline_raw,
        "deadline_anchor": d.deadline_anchor,
        "appeal_flag": bool(d.appeal_flag),
        "ambiguity_flag": bool(d.ambiguity_flag),
        "ambiguity_reason": d.ambiguity_reason,
        "directive_confidence_score": d.directive_confidence_score,
        "source_page": d.source_page,
        "source_quote": d.source_quote,
        "grounding_status": d.grounding_status,
        "grounding_note": d.grounding_note,
        "status": _status_str(d.status),
        "confidence_fields": confidence_fields,
        "action_plan": (
            {
                "status": d.action_plan.status,
                "action": d.action_plan.action,
                "department": d.action_plan.department,
                "timeline_days": d.action_plan.timeline_days,
                "nature": d.action_plan.nature,
                "appeal_consideration": d.action_plan.appeal_consideration,
                "compliance_steps": d.action_plan.compliance_steps or [],
                "generation_source": d.action_plan.generation_source,
                "model_used": d.action_plan.model_used,
                "tokens_in": int(d.action_plan.tokens_in or 0),
                "tokens_out": int(d.action_plan.tokens_out or 0),
                "generation_time_seconds": d.action_plan.generation_time_seconds,
            }
            if d.action_plan
            else None
        ),
        "review_logs": [_serialize_log(log) for log in (d.review_logs or [])],
    }


@router.get("/directive/{directive_id}/logs")
def get_directive_logs(directive_id: int, db: Session = Depends(get_db)):
    """Return the immutable audit trail for a single directive."""
    directive = db.query(Directive.id).filter(Directive.id == directive_id).first()
    if not directive:
        raise HTTPException(status_code=404, detail=f"Directive {directive_id} not found.")
    logs = (
        db.query(ReviewLog)
        .filter(ReviewLog.directive_id == directive_id)
        .order_by(ReviewLog.timestamp.desc(), ReviewLog.id.desc())
        .all()
    )
    return {"directive_id": directive_id, "total": len(logs), "logs": [_serialize_log(l) for l in logs]}


@router.get("/{case_id}")
def get_directives_for_case(case_id: int, db: Session = Depends(get_db)):
    """Return full case metadata, PDF URL, and all directives for the HITL review portal."""
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise HTTPException(status_code=404, detail=f"Case {case_id} not found.")

    directives = (
        db.query(Directive)
        .options(
            joinedload(Directive.confidence_fields),
            joinedload(Directive.action_plan),
            joinedload(Directive.review_logs),
        )
        .filter(Directive.case_id == case_id)
        .order_by(Directive.id.asc())
        .all()
    )

    statuses = [_status_str(d.status) for d in directives]
    verified = sum(1 for s in statuses if s == DirectiveReviewStatus.VERIFIED.value)
    rejected = sum(1 for s in statuses if s == DirectiveReviewStatus.REJECTED.value)
    pending = sum(1 for s in statuses if s == DirectiveReviewStatus.PENDING.value)
    has_pdf = _resolve_safe_pdf_path(case.pdf_path) is not None

    return {
        "case_id": case.id,
        "case_number": case.case_number,
        "court_name": case.court_name,
        "date_of_order": case.date_of_order.isoformat() if case.date_of_order else None,
        "pdf_filename": case.pdf_filename,
        "pdf_url": f"/api/cases/{case.id}/pdf" if has_pdf else None,
        "page_count": case.page_count,
        "truncated": bool(case.truncated),
        "source": case.source,
        "status": case.status,
        "total": len(directives),
        "reviewed": verified + rejected,
        "verified": verified,
        "rejected": rejected,
        "pending": pending,
        "directives": [_serialize_directive(d) for d in directives],
    }


@router.patch("/{directive_id}/approve")
def approve(
    directive_id: int,
    body: ApproveRequest,
    db: Session = Depends(get_db),
):
    """Approve a directive and promote it to the Trusted Dashboard."""
    try:
        d = approve_directive(directive_id, body.reviewer_id or "reviewer", db)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "message": "Directive approved",
        "directive_id": d.id,
        "status": _status_str(d.status),
    }


@router.patch("/{directive_id}/edit")
def edit_and_approve(
    directive_id: int,
    body: EditApproveRequest,
    db: Session = Depends(get_db),
):
    """Edit extracted fields, validate them, log the diff, and approve the directive."""
    try:
        d = approve_directive(
            directive_id,
            body.reviewer_id or "reviewer",
            db,
            corrected_value=body.corrected_value,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValidationInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "message": "Directive edited and approved",
        "directive_id": d.id,
        "status": _status_str(d.status),
    }


@router.patch("/{directive_id}/reject")
def reject(
    directive_id: int,
    body: RejectRequest,
    db: Session = Depends(get_db),
):
    """Reject a directive with a mandatory audit reason."""
    try:
        d = reject_directive(
            directive_id,
            body.reviewer_id or "reviewer",
            body.rejection_reason,
            db,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValidationInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "message": "Directive rejected",
        "directive_id": d.id,
        "status": _status_str(d.status),
    }


@router.patch("/{directive_id}/reset")
def reset(
    directive_id: int,
    body: ResetRequest,
    db: Session = Depends(get_db),
):
    """Persistently reset a directive back to pending review with an audit log entry."""
    try:
        d = reset_directive(directive_id, body.reviewer_id or "reviewer", db)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "message": "Directive reset to pending review",
        "directive_id": d.id,
        "status": _status_str(d.status),
    }
