from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session, joinedload

from core.config import BACKEND_DIR, get_settings
from db.database import get_db
from db.models_sql import Case, DirectiveReviewStatus

router = APIRouter(prefix="/api/cases", tags=["cases"])


def _resolve_safe_pdf_path(stored_path: Optional[str]) -> Optional[Path]:
    if not stored_path:
        return None
    settings = get_settings()
    candidate = Path(stored_path)
    if not candidate.is_absolute():
        candidate = BACKEND_DIR / candidate
    resolved = candidate.resolve()

    upload_root = settings.upload_dir.resolve()
    mock_root = settings.mock_pdfs_dir.resolve()
    if not (resolved.is_relative_to(upload_root) or resolved.is_relative_to(mock_root)):
        return None
    if not resolved.is_file():
        return None
    return resolved


def _serialize_case_summary(case: Case) -> dict:
    directives = case.directives or []
    statuses = [d.status.value if hasattr(d.status, "value") else str(d.status) for d in directives]
    pending = sum(1 for s in statuses if s == DirectiveReviewStatus.PENDING.value)
    verified = sum(1 for s in statuses if s == DirectiveReviewStatus.VERIFIED.value)
    rejected = sum(1 for s in statuses if s == DirectiveReviewStatus.REJECTED.value)
    has_pdf = _resolve_safe_pdf_path(case.pdf_path) is not None

    return {
        "id": case.id,
        "case_number": case.case_number,
        "court_name": case.court_name,
        "date_of_order": case.date_of_order.isoformat() if case.date_of_order else None,
        "pdf_filename": case.pdf_filename,
        "pdf_url": f"/api/cases/{case.id}/pdf" if has_pdf else None,
        "page_count": case.page_count,
        "source": case.source,
        "status": case.status,
        "total_directives": len(directives),
        "pending_count": pending,
        "verified_count": verified,
        "rejected_count": rejected,
        "created_at": case.created_at.isoformat() if case.created_at else None,
    }


@router.get("")
def list_cases(db: Session = Depends(get_db)):
    """List all ingested cases ordered newest-first with directive review counts."""
    cases = (
        db.query(Case)
        .options(joinedload(Case.directives))
        .order_by(Case.created_at.desc(), Case.id.desc())
        .all()
    )
    items = [_serialize_case_summary(c) for c in cases]
    return {"total": len(items), "cases": items}


@router.get("/{case_id}")
def get_case(case_id: int, db: Session = Depends(get_db)):
    """Fetch metadata and review progress for a single case."""
    case = (
        db.query(Case)
        .options(joinedload(Case.directives))
        .filter(Case.id == case_id)
        .first()
    )
    if not case:
        raise HTTPException(status_code=404, detail=f"Case {case_id} not found.")
    return _serialize_case_summary(case)


@router.get("/{case_id}/pdf")
def serve_case_pdf(case_id: int, db: Session = Depends(get_db)):
    """Stream the actual judgment PDF securely for the split-screen PDF viewer."""
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise HTTPException(status_code=404, detail=f"Case {case_id} not found.")

    pdf_file = _resolve_safe_pdf_path(case.pdf_path)
    if pdf_file is None:
        raise HTTPException(status_code=404, detail="PDF file not found for this case.")

    filename = case.pdf_filename or pdf_file.name
    return FileResponse(
        path=str(pdf_file),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{filename}"',
            "Cache-Control": "private, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/{case_id}")
def delete_case(case_id: int, db: Session = Depends(get_db)):
    """Delete a case, cascading its directives, logs, and alerts.

    Removes uploaded PDFs inside `upload_dir` while leaving `mock_pdfs/` intact.
    """
    settings = get_settings()
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise HTTPException(status_code=404, detail=f"Case {case_id} not found.")

    pdf_file = _resolve_safe_pdf_path(case.pdf_path)
    case_number = case.case_number

    db.delete(case)
    db.commit()

    if pdf_file is not None and pdf_file.is_relative_to(settings.upload_dir.resolve()):
        try:
            pdf_file.unlink()
        except OSError:
            pass

    return {"message": f"Case '{case_number}' deleted.", "case_id": case_id}
