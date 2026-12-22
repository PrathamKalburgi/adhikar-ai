from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session, joinedload

from db.database import get_db
from db.models_sql import Alert, Directive
from services.alert_service import run_alert_check

router = APIRouter(prefix="/api/alerts", tags=["alerts"])


@router.post("/run")
def trigger_alerts(db: Session = Depends(get_db)):
    """Check verified, non-appealed upcoming deadlines and dispatch alert emails."""
    return run_alert_check(db)


@router.get("")
def get_alert_logs(db: Session = Depends(get_db)):
    """Retrieve the 100 most recent dispatched or simulated alerts."""
    alerts = (
        db.query(Alert)
        .options(joinedload(Alert.directive).joinedload(Directive.case))
        .order_by(Alert.sent_at.desc(), Alert.id.desc())
        .limit(100)
        .all()
    )

    logs = []
    for alert in alerts:
        directive = alert.directive
        case = directive.case if directive else None
        logs.append(
            {
                "id": alert.id,
                "directive_id": alert.directive_id,
                "directive_code": directive.directive_code if directive else None,
                "case_id": directive.case_id if directive else None,
                "case_number": case.case_number if case else None,
                "department": directive.responsible_entity if directive else None,
                "officer_email": alert.officer_email,
                "deadline": alert.deadline.isoformat() if alert.deadline else None,
                "sent_at": alert.sent_at.isoformat() if alert.sent_at else None,
                "status": alert.status,
            }
        )

    return {"total": len(logs), "alerts": logs}
