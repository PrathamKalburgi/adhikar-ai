from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from sqlalchemy.orm import Session

from core.config import get_settings
from db.database import SessionLocal
from db.models_sql import IngestionJob
from services.action_plan_service import generate_action_plans_for_case
from services.db_service import save_case_to_db
from services.extraction_service import (
    ExtractionConfigError,
    ExtractionError,
    PDFParseError,
    inspect_pdf,
    run_extraction,
)
from services.grounding_service import ground_directives_against_pdf
from services.normalization_service import normalize_extraction

logger = logging.getLogger(__name__)

PIPELINE_STAGES: list[tuple[str, int, str]] = [
    ("queued", 5, "Queued for processing"),
    ("reading_pdf", 18, "Reading court judgment PDF"),
    ("extracting", 42, "Extracting directives with Gemini"),
    ("normalizing", 62, "Normalizing departments and deadlines"),
    ("verifying_quotes", 74, "Verifying quotes against source PDF pages"),
    ("planning", 84, "Generating compliance action plans in parallel"),
    ("saving", 95, "Saving case and audit metadata"),
    ("completed", 100, "Ready for human review"),
]


def create_ingestion_job(
    db: Session,
    *,
    source: str,
    pdf_path: str,
    pdf_filename: str,
    source_ref: Optional[str] = None,
) -> IngestionJob:
    job = IngestionJob(
        id=str(uuid.uuid4()),
        source=source,
        source_ref=source_ref,
        pdf_path=pdf_path,
        pdf_filename=pdf_filename,
        status="queued",
        stage="queued",
        progress_pct=5,
        message="Queued for processing",
        model_used=get_settings().gemini_model,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def _update_job(job_id: str, **fields: Any) -> None:
    db = SessionLocal()
    try:
        job = db.query(IngestionJob).filter(IngestionJob.id == job_id).first()
        if not job:
            return
        for key, value in fields.items():
            setattr(job, key, value)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed to update job %s", job_id)
    finally:
        db.close()


def serialize_job(job: IngestionJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "source": job.source,
        "source_ref": job.source_ref,
        "pdf_filename": job.pdf_filename,
        "case_id": job.case_id,
        "status": job.status,
        "stage": job.stage,
        "progress_pct": job.progress_pct,
        "message": job.message,
        "error_message": job.error_message,
        "model_used": job.model_used,
        "extraction_mode": job.extraction_mode,
        "directives_found": job.directives_found,
        "quotes_verified": job.quotes_verified,
        "quotes_relocated": job.quotes_relocated,
        "quotes_ungrounded": job.quotes_ungrounded,
        "truncated": bool(job.truncated),
        "tokens_in": job.tokens_in,
        "tokens_out": job.tokens_out,
        "duration_seconds": job.duration_seconds,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
    }


def execute_ingestion_job(
    job_id: str,
    *,
    absolute_pdf_path: str,
    relative_pdf_path: str,
    source: str,
    pdf_filename: str,
    fallback_case_number: Optional[str] = None,
    fallback_court: Optional[str] = None,
    fallback_date_of_order: Optional[str] = None,
    cleanup_on_failure: bool = False,
) -> None:
    """Execute the full AI compliance pipeline with durable stage updates.

    Runs outside the HTTP request lifecycle with its own DB sessions so long-running
    Gemini HTTP calls never hold database locks.
    """
    settings = get_settings()
    started = time.perf_counter()

    try:
        # Stage 1: Inspect PDF & detect scanned vs digital text
        _update_job(
            job_id,
            status="running",
            stage="reading_pdf",
            progress_pct=18,
            message="Reading PDF pages and checking text layer...",
        )
        inspection = inspect_pdf(absolute_pdf_path)

        # Stage 2: Extract structured directives via Gemini 3.5 Flash-Lite
        mode_label = "native multimodal PDF" if inspection.is_scanned else f"{inspection.pages_extracted}/{inspection.page_count} text pages"
        _update_job(
            job_id,
            stage="extracting",
            progress_pct=42,
            message=f"Extracting directives with {settings.gemini_model} ({mode_label})...",
            extraction_mode="native_pdf" if inspection.is_scanned else "text",
            truncated=inspection.truncated,
        )
        raw_extraction = run_extraction(absolute_pdf_path, inspection=inspection)

        tokens_in = int(raw_extraction.get("tokens_in") or 0)
        tokens_out = int(raw_extraction.get("tokens_out") or 0)

        # Stage 3: Deterministic normalization
        _update_job(
            job_id,
            stage="normalizing",
            progress_pct=62,
            message="Normalizing government entities and resolving deadlines...",
            tokens_in=tokens_in,
            tokens_out=tokens_out,
        )
        normalized_data = normalize_extraction(
            raw_extraction,
            source=source,
            fallback_case_number=fallback_case_number,
            fallback_court=fallback_court,
            fallback_date_of_order=fallback_date_of_order,
            pdf_filename=pdf_filename,
        )
        normalized_data["pdf_path"] = relative_pdf_path

        # Stage 4: Deterministic quote & source-page grounding check
        _update_job(
            job_id,
            stage="verifying_quotes",
            progress_pct=74,
            message="Grounding extracted quotes against real PDF pages...",
        )
        grounding = ground_directives_against_pdf(
            normalized_data.get("directives") or [],
            pages_text=raw_extraction.get("pages_text") or inspection.pages_text,
            extraction_mode=raw_extraction.get("extraction_mode") or "text",
        )

        # Stage 5: Parallel compliance action plan generation
        directives_count = len(normalized_data.get("directives") or [])
        _update_job(
            job_id,
            stage="planning",
            progress_pct=84,
            message=f"Generating action plans for {directives_count} directive(s) in parallel...",
            directives_found=directives_count,
            quotes_verified=grounding.verified,
            quotes_relocated=grounding.relocated,
            quotes_ungrounded=grounding.ungrounded,
        )
        action_plans = generate_action_plans_for_case(normalized_data)
        for plan in action_plans:
            tokens_in += int(plan.get("tokens_in") or 0)
            tokens_out += int(plan.get("tokens_out") or 0)

        # Stage 6: Atomic DB persistence
        _update_job(
            job_id,
            stage="saving",
            progress_pct=95,
            message="Saving verified structure to database...",
            tokens_in=tokens_in,
            tokens_out=tokens_out,
        )
        db = SessionLocal()
        try:
            case = save_case_to_db(normalized_data, db, action_plans=action_plans)
            case_id = case.id
            case_number = case.case_number
        finally:
            db.close()

        duration = round(time.perf_counter() - started, 2)
        _update_job(
            job_id,
            status="completed",
            stage="completed",
            progress_pct=100,
            case_id=case_id,
            message=f"Ready for human review: {case_number} ({directives_count} directive(s))",
            model_used=raw_extraction.get("model_used") or settings.gemini_model,
            extraction_mode=raw_extraction.get("extraction_mode") or "text",
            directives_found=directives_count,
            quotes_verified=grounding.verified,
            quotes_relocated=grounding.relocated,
            quotes_ungrounded=grounding.ungrounded,
            truncated=bool(raw_extraction.get("truncated", False)),
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            duration_seconds=duration,
            completed_at=datetime.now(timezone.utc),
        )
    except (PDFParseError, ExtractionConfigError, ExtractionError, Exception) as exc:
        duration = round(time.perf_counter() - started, 2)
        logger.exception("Ingestion job %s failed", job_id)
        _update_job(
            job_id,
            status="failed",
            stage="failed",
            error_message=str(exc),
            message=f"Pipeline failed: {exc}",
            duration_seconds=duration,
            completed_at=datetime.now(timezone.utc),
        )
        if cleanup_on_failure:
            path = Path(absolute_pdf_path)
            if path.exists():
                try:
                    path.unlink()
                except OSError:
                    logger.warning("Failed to clean up temp upload %s", path)
