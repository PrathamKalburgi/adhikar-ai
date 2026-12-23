from __future__ import annotations

from typing import Any, Optional

from sqlalchemy.orm import Session

from db.models_sql import (
    Case,
    ComplianceStatus,
    Directive,
    DirectiveReviewStatus,
    ReviewLog,
)
from normalization.date_standardizer import parse_iso_date
from services.action_plan_service import compute_appeal_consideration, compute_timeline_days

ALLOWED_COMPLIANCE_STATUSES = {
    ComplianceStatus.VERIFIED.value,
    ComplianceStatus.IN_PROGRESS.value,
    ComplianceStatus.COMPLIED.value,
    ComplianceStatus.OVERDUE.value,
}


class NotFoundError(LookupError):
    """Raised when a requested record does not exist."""


class InvalidTransitionError(ValueError):
    """Raised when a workflow state transition violates HITL rules."""


class ValidationInputError(ValueError):
    """Raised when user-supplied field values are malformed."""


def _get_directive_or_raise(directive_id: int, db: Session) -> Directive:
    directive = db.query(Directive).filter(Directive.id == directive_id).first()
    if not directive:
        raise NotFoundError(f"Directive {directive_id} not found")
    return directive


def _snapshot_directive(directive: Directive) -> dict[str, Any]:
    return {
        "directive_text": directive.directive_text,
        "responsible_entity": directive.responsible_entity,
        "deadline": directive.deadline.isoformat() if directive.deadline else None,
        "deadline_raw": directive.deadline_raw,
        "appeal_flag": bool(directive.appeal_flag),
        "status": directive.status.value if hasattr(directive.status, "value") else str(directive.status),
    }


def _recompute_case_status(case_id: int, db: Session) -> None:
    directives = (
        db.query(Directive.status)
        .filter(Directive.case_id == case_id)
        .all()
    )
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        return
    if not directives:
        case.status = "pending_review"
        return

    statuses = [row[0].value if hasattr(row[0], "value") else str(row[0]) for row in directives]
    pending = sum(1 for s in statuses if s == DirectiveReviewStatus.PENDING.value)
    verified = sum(1 for s in statuses if s == DirectiveReviewStatus.VERIFIED.value)

    if pending == len(statuses):
        case.status = "pending_review"
    elif pending > 0:
        case.status = "partially_reviewed"
    elif verified > 0:
        case.status = "verified"
    else:
        case.status = "rejected"


def approve_directive(
    directive_id: int,
    reviewer_id: str,
    db: Session,
    corrected_value: Optional[dict[str, Any]] = None,
) -> Directive:
    try:
        directive = _get_directive_or_raise(directive_id, db)
        original = _snapshot_directive(directive)
        action = "approved"
        applied_changes: Optional[dict[str, Any]] = None

        if corrected_value is not None:
            action = "edited"
            applied_changes = {}

            if "directive_text" in corrected_value:
                new_text = (corrected_value["directive_text"] or "").strip()
                if not new_text:
                    raise ValidationInputError("directive_text cannot be empty.")
                directive.directive_text = new_text
                applied_changes["directive_text"] = new_text

            if "responsible_entity" in corrected_value:
                raw_entity = corrected_value["responsible_entity"]
                new_entity = raw_entity.strip() if isinstance(raw_entity, str) and raw_entity.strip() else None
                directive.responsible_entity = new_entity
                directive.responsible_entities = [new_entity] if new_entity else None
                if directive.action_plan and new_entity:
                    directive.action_plan.department = new_entity
                applied_changes["responsible_entity"] = new_entity

            if "deadline" in corrected_value:
                raw_deadline = corrected_value["deadline"]
                if raw_deadline is None or (isinstance(raw_deadline, str) and not raw_deadline.strip()):
                    directive.deadline = None
                    directive.deadline_anchor = "none"
                    applied_changes["deadline"] = None
                else:
                    parsed = parse_iso_date(raw_deadline)
                    if parsed is None:
                        raise ValidationInputError(
                            f"Invalid deadline '{raw_deadline}'. Expected YYYY-MM-DD."
                        )
                    directive.deadline = parsed
                    directive.deadline_anchor = "explicit_date"
                    applied_changes["deadline"] = parsed.isoformat()
                if directive.action_plan:
                    directive.action_plan.timeline_days = compute_timeline_days(
                        directive.deadline.isoformat() if directive.deadline else None
                    )

            if "deadline_raw" in corrected_value:
                raw_text = corrected_value["deadline_raw"]
                directive.deadline_raw = raw_text.strip() if isinstance(raw_text, str) and raw_text.strip() else None
                applied_changes["deadline_raw"] = directive.deadline_raw

            if "appeal_flag" in corrected_value:
                directive.appeal_flag = bool(corrected_value["appeal_flag"])
                applied_changes["appeal_flag"] = directive.appeal_flag
                if directive.action_plan:
                    directive.action_plan.appeal_consideration = compute_appeal_consideration(
                        directive.appeal_flag,
                        directive.action_plan.appeal_consideration,
                    )

            if corrected_value.get("clear_ambiguity", True):
                directive.ambiguity_flag = False
                directive.ambiguity_reason = None
        else:
            # Explicit human approval resolves extraction ambiguity flags.
            directive.ambiguity_flag = False
            directive.ambiguity_reason = None

        directive.status = DirectiveReviewStatus.VERIFIED
        if directive.action_plan:
            directive.action_plan.status = ComplianceStatus.VERIFIED.value

        db.add(
            ReviewLog(
                directive_id=directive_id,
                reviewer_id=(reviewer_id or "reviewer").strip() or "reviewer",
                action=action,
                original_value=original,
                corrected_value=applied_changes,
            )
        )

        db.flush()
        _recompute_case_status(directive.case_id, db)
        db.commit()
        db.refresh(directive)
        return directive
    except (NotFoundError, ValidationInputError):
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


def reject_directive(
    directive_id: int,
    reviewer_id: str,
    rejection_reason: str,
    db: Session,
) -> Directive:
    reason = (rejection_reason or "").strip()
    if not reason:
        raise ValidationInputError("rejection_reason is required.")

    try:
        directive = _get_directive_or_raise(directive_id, db)
        original = _snapshot_directive(directive)

        directive.status = DirectiveReviewStatus.REJECTED
        if directive.action_plan:
            directive.action_plan.status = ComplianceStatus.REJECTED.value

        db.add(
            ReviewLog(
                directive_id=directive_id,
                reviewer_id=(reviewer_id or "reviewer").strip() or "reviewer",
                action="rejected",
                original_value=original,
                corrected_value=None,
                rejection_reason=reason,
            )
        )

        db.flush()
        _recompute_case_status(directive.case_id, db)
        db.commit()
        db.refresh(directive)
        return directive
    except (NotFoundError, ValidationInputError):
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


def reset_directive(
    directive_id: int,
    reviewer_id: str,
    db: Session,
) -> Directive:
    """Persistently reset a verified/rejected directive back to pending review."""
    try:
        directive = _get_directive_or_raise(directive_id, db)
        original = _snapshot_directive(directive)

        directive.status = DirectiveReviewStatus.PENDING
        if directive.action_plan:
            directive.action_plan.status = ComplianceStatus.PENDING_REVIEW.value

        db.add(
            ReviewLog(
                directive_id=directive_id,
                reviewer_id=(reviewer_id or "reviewer").strip() or "reviewer",
                action="reset",
                original_value=original,
                corrected_value={"status": DirectiveReviewStatus.PENDING.value},
            )
        )

        db.flush()
        _recompute_case_status(directive.case_id, db)
        db.commit()
        db.refresh(directive)
        return directive
    except NotFoundError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


def update_compliance_status(
    directive_id: int,
    new_status: str,
    reviewer_id: str,
    db: Session,
) -> Directive:
    """Update compliance tracking status on a *human-verified* directive."""
    if new_status not in ALLOWED_COMPLIANCE_STATUSES:
        raise ValidationInputError(
            f"status must be one of {sorted(ALLOWED_COMPLIANCE_STATUSES)}"
        )

    try:
        directive = _get_directive_or_raise(directive_id, db)
        review_status = (
            directive.status.value if hasattr(directive.status, "value") else str(directive.status)
        )
        if review_status != DirectiveReviewStatus.VERIFIED.value:
            raise InvalidTransitionError(
                "Only human-verified directives can be updated on the Trusted Dashboard."
            )

        if directive.action_plan is None:
            raise InvalidTransitionError(
                f"Directive {directive_id} has no associated action plan."
            )

        original_status = directive.action_plan.status
        directive.action_plan.status = new_status

        db.add(
            ReviewLog(
                directive_id=directive_id,
                reviewer_id=(reviewer_id or "officer").strip() or "officer",
                action=f"status_update:{new_status}",
                original_value={"action_plan_status": original_status},
                corrected_value={"action_plan_status": new_status},
            )
        )

        db.commit()
        db.refresh(directive)
        return directive
    except (NotFoundError, InvalidTransitionError, ValidationInputError):
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
