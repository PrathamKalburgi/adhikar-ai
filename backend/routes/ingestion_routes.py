from __future__ import annotations

import hashlib
import logging
import re
import threading
import uuid
from pathlib import Path
from typing import Optional

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from fastapi.responses import JSONResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from core.config import BACKEND_DIR, get_settings
from db.database import get_db
from db.models_sql import Case, IngestionJob
from services.extraction_service import PDFParseError, inspect_pdf_pages
from services.job_service import (
    compute_file_sha256,
    create_ingestion_job,
    execute_ingestion_job,
    serialize_job,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["ingestion"])

MOCK_CIS_CATALOG: list[dict[str, str]] = [
    {
        "id": "WP-1234-2024",
        "court": "Karnataka High Court",
        "date": "2024-05-01",
        "filename": "case1.pdf",
    },
    {
        "id": "PIL-56-2023",
        "court": "Supreme Court of India",
        "date": "2023-11-15",
        "filename": "case2.pdf",
    },
    {
        "id": "WA-890-2024",
        "court": "Bombay High Court",
        "date": "2024-02-20",
        "filename": "case3.pdf",
    },
    {
        "id": "WP-445-2024",
        "court": "Delhi High Court",
        "date": "2024-04-10",
        "filename": "case4.pdf",
    },
]

_SAFE_NAME_RE = re.compile(r"[^\w.\- ()]+")
_DEDUP_LOCK = threading.Lock()


def _sanitize_display_filename(filename: Optional[str]) -> str:
    base = Path(filename or "judgment.pdf").name
    cleaned = _SAFE_NAME_RE.sub("_", base).strip(" ._")
    if not cleaned:
        cleaned = "judgment.pdf"
    if not cleaned.lower().endswith(".pdf"):
        cleaned = f"{cleaned}.pdf"
    return cleaned[:200]


def _relative_storage_path(path: Path) -> str:
    resolved = path.resolve()
    try:
        return resolved.relative_to(BACKEND_DIR.resolve()).as_posix()
    except ValueError:
        return str(resolved)


def _available_mock_cases() -> list[dict[str, str]]:
    settings = get_settings()
    items: list[dict[str, str]] = []
    for entry in MOCK_CIS_CATALOG:
        pdf_file = (settings.mock_pdfs_dir / entry["filename"]).resolve()
        if pdf_file.is_file():
            items.append(
                {
                    "id": entry["id"],
                    "court": entry["court"],
                    "date": entry["date"],
                    "pdf_path": _relative_storage_path(pdf_file),
                    "absolute_path": str(pdf_file),
                    "filename": entry["filename"],
                }
            )
    return items


@router.get("/api/mock-cis/cases")
def list_mock_cases(db: Session = Depends(get_db)):
    """List verified preloaded mock CIS cases annotated with DB import status."""
    available = _available_mock_cases()
    case_ids = [item["id"] for item in available]
    existing_rows = (
        db.query(Case.id, Case.case_number, Case.status)
        .filter(Case.case_number.in_(case_ids))
        .all()
        if case_ids
        else []
    )
    existing_map = {row.case_number: (row.id, row.status) for row in existing_rows}

    cases = []
    for item in available:
        existing = existing_map.get(item["id"])
        page_count: Optional[int] = None
        try:
            page_count = inspect_pdf_pages(item["absolute_path"])
        except PDFParseError:
            page_count = None

        cases.append(
            {
                "id": item["id"],
                "court": item["court"],
                "date": item["date"],
                "filename": item["filename"],
                "page_count": page_count,
                "imported": existing is not None,
                "case_db_id": existing[0] if existing else None,
                "case_status": existing[1] if existing else None,
            }
        )

    return {"total": len(cases), "cases": cases}


def _safe_unlink(path: Path) -> None:
    if path.exists():
        try:
            path.unlink()
        except OSError:
            logger.warning("Failed to remove temporary upload %s", path)


def _dedup_or_create_upload_job(
    db: Session,
    *,
    pdf_sha256: str,
    force: bool,
    original_name: str,
    rel_path: str,
    gemini_api_key: str,
) -> tuple[Optional[JSONResponse], Optional[IngestionJob]]:
    with _DEDUP_LOCK:
        if not force:
            existing = db.query(Case).filter(Case.pdf_sha256 == pdf_sha256).first()
            if existing:
                return (
                    JSONResponse(
                        status_code=status.HTTP_200_OK,
                        content={
                            "message": f"Identical PDF is already imported as {existing.case_number}.",
                            "case_id": existing.id,
                            "case_number": existing.case_number,
                            "status": "already_exists",
                            "directives_count": len(existing.directives or []),
                            "pdf_sha256": pdf_sha256,
                        },
                    ),
                    None,
                )

            existing_job = (
                db.query(IngestionJob)
                .filter(
                    IngestionJob.status.in_(("queued", "running")),
                    IngestionJob.pdf_sha256 == pdf_sha256,
                )
                .first()
            )
            if existing_job:
                return (
                    JSONResponse(
                        status_code=status.HTTP_200_OK,
                        content={
                            "message": "Extraction for an identical PDF is already in progress.",
                            "job_id": existing_job.id,
                            "status": "already_queued",
                            "stage": existing_job.stage,
                            "progress_pct": existing_job.progress_pct,
                            "pdf_sha256": existing_job.pdf_sha256 or pdf_sha256,
                        },
                    ),
                    None,
                )

        if not gemini_api_key:
            raise HTTPException(
                status_code=503,
                detail="GEMINI_API_KEY is not configured. Add it to backend/.env to run extraction.",
            )

        job = create_ingestion_job(
            db,
            source="upload",
            source_ref=original_name,
            pdf_path=rel_path,
            pdf_filename=original_name,
            pdf_sha256=pdf_sha256,
        )
        return None, job


@router.post("/api/extract/{case_id}", status_code=status.HTTP_202_ACCEPTED)
def trigger_mock_extraction(
    case_id: str,
    background_tasks: BackgroundTasks,
    force: bool = Query(False, description="Create a new copy even if already imported"),
    db: Session = Depends(get_db),
):
    """Queue asynchronous AI extraction for a preloaded mock CIS court judgment."""
    target_case = next((c for c in _available_mock_cases() if c["id"] == case_id), None)
    if not target_case:
        raise HTTPException(status_code=404, detail=f"Mock CIS case '{case_id}' not found.")

    pdf_sha256 = compute_file_sha256(Path(target_case["absolute_path"]))

    settings = get_settings()
    with _DEDUP_LOCK:
        if not force:
            existing = (
                db.query(Case)
                .filter(or_(Case.case_number == case_id, Case.pdf_sha256 == pdf_sha256))
                .first()
            )
            if existing:
                return JSONResponse(
                    status_code=status.HTTP_200_OK,
                    content={
                        "message": f"Case {case_id} is already imported.",
                        "case_id": existing.id,
                        "case_number": existing.case_number,
                        "status": "already_exists",
                        "directives_count": len(existing.directives or []),
                        "pdf_sha256": pdf_sha256,
                    },
                )

            existing_job = (
                db.query(IngestionJob)
                .filter(
                    IngestionJob.status.in_(("queued", "running")),
                    or_(
                        IngestionJob.source_ref == case_id,
                        IngestionJob.pdf_sha256 == pdf_sha256,
                    ),
                )
                .first()
            )
            if existing_job:
                return JSONResponse(
                    status_code=status.HTTP_200_OK,
                    content={
                        "message": f"Extraction for {case_id} is already in progress.",
                        "job_id": existing_job.id,
                        "status": "already_queued",
                        "stage": existing_job.stage,
                        "progress_pct": existing_job.progress_pct,
                        "pdf_sha256": existing_job.pdf_sha256 or pdf_sha256,
                    },
                )

        if not settings.gemini_api_key:
            raise HTTPException(
                status_code=503,
                detail="GEMINI_API_KEY is not configured. Add it to backend/.env to run extraction.",
            )

        job = create_ingestion_job(
            db,
            source="mock_api",
            source_ref=target_case["id"],
            pdf_path=target_case["pdf_path"],
            pdf_filename=target_case["filename"],
            pdf_sha256=pdf_sha256,
        )

    background_tasks.add_task(
        execute_ingestion_job,
        job.id,
        absolute_pdf_path=target_case["absolute_path"],
        relative_pdf_path=target_case["pdf_path"],
        source="mock_api",
        pdf_filename=target_case["filename"],
        pdf_sha256=pdf_sha256,
        fallback_case_number=target_case["id"],
        fallback_court=target_case["court"],
        fallback_date_of_order=target_case["date"],
        cleanup_on_failure=False,
    )

    return {
        "message": f"Extraction queued for {case_id}",
        "job_id": job.id,
        "status": "queued",
        "stage": job.stage,
        "progress_pct": job.progress_pct,
        "model_used": job.model_used,
        "pdf_sha256": pdf_sha256,
    }


@router.post("/api/cases/upload", status_code=status.HTTP_202_ACCEPTED)
async def upload_and_process_pdf(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    force: bool = Query(False, description="Process upload even if an identical PDF exists or is queued"),
    db: Session = Depends(get_db),
):
    """Validate and persist an uploaded PDF, then queue async AI extraction."""
    settings = get_settings()
    settings.ensure_directories()

    original_name = _sanitize_display_filename(file.filename)
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are allowed.")

    stored_name = f"{uuid.uuid4().hex}.pdf"
    dest_path = (settings.upload_dir / stored_name).resolve()
    if not dest_path.is_relative_to(settings.upload_dir.resolve()):
        raise HTTPException(status_code=400, detail="Invalid upload path.")

    total_bytes = 0
    header_checked = False
    hasher = hashlib.sha256()
    try:
        with dest_path.open("wb") as out:
            while True:
                chunk = await file.read(64 * 1024)
                if not chunk:
                    break
                if not header_checked:
                    header_checked = True
                    if not chunk.startswith(b"%PDF-"):
                        raise HTTPException(
                            status_code=400,
                            detail="Uploaded file is not a valid PDF document (invalid file header).",
                        )
                total_bytes += len(chunk)
                if total_bytes > settings.max_upload_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"PDF exceeds maximum upload size of {settings.max_upload_mb} MB.",
                    )
                hasher.update(chunk)
                out.write(chunk)

        if total_bytes == 0:
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")

        pdf_sha256 = hasher.hexdigest()

        # Validate PDF opens cleanly off the event loop before queueing background job
        try:
            page_count = await run_in_threadpool(inspect_pdf_pages, str(dest_path))
        except PDFParseError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        rel_path = _relative_storage_path(dest_path)
        dedup_response, job = await run_in_threadpool(
            _dedup_or_create_upload_job,
            db,
            pdf_sha256=pdf_sha256,
            force=force,
            original_name=original_name,
            rel_path=rel_path,
            gemini_api_key=settings.gemini_api_key,
        )

        if dedup_response is not None:
            _safe_unlink(dest_path)
            return dedup_response

        assert job is not None

        fallback_number = Path(original_name).stem.upper()[:100]
        background_tasks.add_task(
            execute_ingestion_job,
            job.id,
            absolute_pdf_path=str(dest_path),
            relative_pdf_path=rel_path,
            source="upload",
            pdf_filename=original_name,
            pdf_sha256=pdf_sha256,
            fallback_case_number=fallback_number,
            cleanup_on_failure=True,
        )

        return {
            "message": "PDF uploaded and extraction queued.",
            "job_id": job.id,
            "pdf_filename": original_name,
            "pdf_sha256": pdf_sha256,
            "page_count": page_count,
            "status": "queued",
            "stage": job.stage,
            "progress_pct": job.progress_pct,
            "model_used": job.model_used,
        }
    except Exception:
        _safe_unlink(dest_path)
        raise
    finally:
        await file.close()


@router.get("/api/jobs")
def list_ingestion_jobs(
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """List recent ingestion pipeline jobs ordered newest-first."""
    jobs = (
        db.query(IngestionJob)
        .order_by(IngestionJob.created_at.desc(), IngestionJob.id.desc())
        .limit(limit)
        .all()
    )
    return {"total": len(jobs), "jobs": [serialize_job(job) for job in jobs]}


@router.get("/api/jobs/{job_id}")
def get_ingestion_job(job_id: str, db: Session = Depends(get_db)):
    """Poll live status, stage progress, grounding metrics, and token usage for a job."""
    job = db.query(IngestionJob).filter(IngestionJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
    return serialize_job(job)
