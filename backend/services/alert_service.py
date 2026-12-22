from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session, joinedload

from core.config import get_settings
from db.models_sql import ActionPlan, Alert, ComplianceStatus, Directive, DirectiveReviewStatus

try:
    import resend

    RESEND_AVAILABLE = True
except ImportError:
    RESEND_AVAILABLE = False

logger = logging.getLogger(__name__)


def _utc_today() -> date:
    return datetime.now(timezone.utc).date()


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def run_alert_check(db: Session) -> dict[str, Any]:
    """Find verified, non-appealed, uncomplied directives with approaching deadlines.

    Separates `sent`, `simulated`, and `failed` outcomes honestly and deduplicates
    repeat alerts sent for the same directive on the same UTC day.
    """
    settings = get_settings()
    today = _utc_today()
    day_start = datetime.combine(today, time.min, tzinfo=timezone.utc)
    cutoff_date = today + timedelta(days=settings.alert_window_days)

    target_directives = (
        db.query(Directive)
        .join(ActionPlan, ActionPlan.directive_id == Directive.id)
        .options(joinedload(Directive.case), joinedload(Directive.action_plan))
        .filter(Directive.status == DirectiveReviewStatus.VERIFIED)
        .filter(Directive.appeal_flag.is_(False))
        .filter(Directive.deadline.isnot(None))
        .filter(Directive.deadline <= cutoff_date)
        .filter(ActionPlan.status != ComplianceStatus.COMPLIED.value)
        .filter(ActionPlan.status != ComplianceStatus.REJECTED.value)
        .all()
    )

    alerts_sent = 0
    alerts_simulated = 0
    alerts_failed = 0
    skipped = 0

    for directive in target_directives:
        recent_alert = (
            db.query(Alert)
            .filter(Alert.directive_id == directive.id)
            .order_by(Alert.sent_at.desc())
            .first()
        )
        recent_ts = _as_utc(recent_alert.sent_at) if recent_alert else None
        if recent_ts is not None and recent_ts >= day_start and recent_alert.status in ("sent", "simulated"):
            skipped += 1
            continue

        days_remaining = (directive.deadline - today).days
        case_number = directive.case.case_number if directive.case else "Unknown Case"
        department = directive.responsible_entity or "Unknown Department"
        action_text = directive.action_plan.action if directive.action_plan else "Review directive"
        urgency_prefix = "OVERDUE" if days_remaining < 0 else f"{days_remaining}d left"

        subject = f"Action Required ({urgency_prefix}): [{case_number}]"
        body = (
            f"Directive: {directive.directive_text}\n"
            f"Department: {department}\n"
            f"Deadline: {directive.deadline.isoformat()}\n"
            f"Days Remaining: {days_remaining}\n\n"
            f"Action Required: {action_text}\n\n"
            f"Open Dashboard: /dashboard"
        )

        outcome = _send_email(
            to_email=settings.demo_officer_email,
            subject=subject,
            body=body,
        )

        db.add(
            Alert(
                directive_id=directive.id,
                officer_email=settings.demo_officer_email,
                sent_at=datetime.now(timezone.utc),
                deadline=directive.deadline,
                status=outcome,
            )
        )
        if outcome == "sent":
            alerts_sent += 1
        elif outcome == "simulated":
            alerts_simulated += 1
        else:
            alerts_failed += 1

    db.commit()

    return {
        "message": "Alert check completed",
        "alerts_sent": alerts_sent,
        "alerts_simulated": alerts_simulated,
        "alerts_failed": alerts_failed,
        "skipped_already_sent": skipped,
        "targets_found": len(target_directives),
        "window_days": settings.alert_window_days,
    }


def _send_email(to_email: str, subject: str, body: str) -> str:
    """Dispatch email via Resend; return 'sent', 'simulated', or 'failed'."""
    settings = get_settings()
    if not RESEND_AVAILABLE or not settings.resend_api_key:
        logger.info("SIMULATED ALERT to %s | Subject: %s", to_email, subject)
        return "simulated"

    resend.api_key = settings.resend_api_key
    params = {
        "from": settings.sender_email,
        "to": [to_email],
        "subject": subject,
        "text": body,
    }
    try:
        response = resend.Emails.send(params)
        if isinstance(response, dict) and response.get("id"):
            logger.info("Alert email sent via Resend. ID=%s", response["id"])
            return "sent"
        logger.error("Unexpected Resend response: %r", response)
        return "failed"
    except Exception as exc:
        logger.error("Resend API error: %s", exc)
        return "failed"
