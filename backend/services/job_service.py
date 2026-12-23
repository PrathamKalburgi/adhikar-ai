from __future__ import annotations

import copy
import difflib
import hashlib
import logging
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from sqlalchemy.exc import OperationalError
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
    run_targeted_repair,
)
from services.grounding_service import GroundingStats, ground_directives_against_pdf
from services.normalization_service import normalize_extraction

logger = logging.getLogger(__name__)

_UPDATE_RETRY_BACKOFFS = (0.1, 0.25, 0.5)
_HASH_CHUNK_SIZE = 64 * 1024
_DISMISSAL_RE = re.compile(
    r"\b(?:dismissed|withdrawn|not pressed|rejected in limine)\b",
    re.IGNORECASE,
)

PIPELINE_STAGES: list[tuple[str, int, str]] = [
    ("queued", 5, "Queued for processing"),
    ("reading_pdf", 18, "Reading court judgment PDF"),
    ("extracting", 42, "Extracting directives with Gemini"),
    ("normalizing", 62, "Normalizing departments and deadlines"),
    ("verifying_quotes", 74, "Verifying quotes against source PDF pages"),
    ("repairing", 78, "Re-verifying flagged directives against source PDF"),
    ("planning", 84, "Generating compliance action plans in parallel"),
    ("saving", 95, "Saving case and audit metadata"),
    ("completed", 100, "Ready for human review"),
]


def compute_file_sha256(path: Path) -> str:
    """Compute hex SHA-256 digest for a file using 64 KB streaming chunks."""
    hasher = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(_HASH_CHUNK_SIZE)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def recover_orphaned_jobs() -> int:
    """Mark jobs left queued or running across a server restart as failed."""
    db = SessionLocal()
    try:
        orphans = (
            db.query(IngestionJob)
            .filter(IngestionJob.status.in_(("queued", "running")))
            .all()
        )
        if not orphans:
            return 0
        now = datetime.now(timezone.utc)
        for job in orphans:
            job.status = "failed"
            job.stage = "failed"
            job.error_message = "Interrupted by server restart"
            job.message = "Interrupted by server restart"
            job.completed_at = now
        db.commit()
        return len(orphans)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def create_ingestion_job(
    db: Session,
    *,
    source: str,
    pdf_path: str,
    pdf_filename: str,
    source_ref: Optional[str] = None,
    pdf_sha256: Optional[str] = None,
) -> IngestionJob:
    job = IngestionJob(
        id=str(uuid.uuid4()),
        source=source,
        source_ref=source_ref,
        pdf_path=pdf_path,
        pdf_filename=pdf_filename,
        pdf_sha256=pdf_sha256,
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
    max_attempts = len(_UPDATE_RETRY_BACKOFFS) + 1
    for attempt in range(max_attempts):
        db = SessionLocal()
        try:
            job = db.query(IngestionJob).filter(IngestionJob.id == job_id).first()
            if not job:
                return
            for key, value in fields.items():
                setattr(job, key, value)
            db.commit()
            return
        except OperationalError as exc:
            db.rollback()
            if attempt < len(_UPDATE_RETRY_BACKOFFS):
                backoff = _UPDATE_RETRY_BACKOFFS[attempt]
                logger.warning(
                    "Transient DB error updating job %s (attempt %d/%d); retrying in %.2fs: %s",
                    job_id,
                    attempt + 1,
                    max_attempts,
                    backoff,
                    exc,
                )
                time.sleep(backoff)
            else:
                logger.exception("Failed to update job %s after %d attempts", job_id, max_attempts)
        except Exception:
            db.rollback()
            logger.exception("Failed to update job %s", job_id)
            return
        finally:
            db.close()


def serialize_job(job: IngestionJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "source": job.source,
        "source_ref": job.source_ref,
        "pdf_filename": job.pdf_filename,
        "pdf_sha256": job.pdf_sha256,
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
        "fallback_plans": int(job.fallback_plans or 0),
        "repaired_directives": int(job.repaired_directives or 0),
        "warnings_count": int(job.warnings_count or 0),
        "truncated": bool(job.truncated),
        "tokens_in": job.tokens_in,
        "tokens_out": job.tokens_out,
        "duration_seconds": job.duration_seconds,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
    }


_GROUNDING_RANK = {
    "verified": 2,
    "relocated": 1,
    "ungrounded": 0,
}


def _recompute_grounding_stats(directives: list[dict[str, Any]]) -> GroundingStats:
    stats = GroundingStats()
    for d in directives:
        status = d.get("grounding_status")
        if status == "verified":
            stats.verified += 1
        elif status == "relocated":
            stats.relocated += 1
        elif status == "ungrounded":
            stats.ungrounded += 1
        elif status == "skipped":
            stats.skipped += 1
    return stats


def _fixed_metadata_gap(old_dir: dict[str, Any], new_dir: dict[str, Any]) -> bool:
    if old_dir.get("responsible_entity") is None and new_dir.get("responsible_entity") is not None:
        return True
    old_dl_raw = old_dir.get("deadline_raw")
    if (
        isinstance(old_dl_raw, str)
        and old_dl_raw.strip()
        and old_dir.get("deadline_resolved") is None
        and new_dir.get("deadline_resolved") is not None
    ):
        return True
    return False


def _directive_needs_repair(directive: dict[str, Any]) -> bool:
    if directive.get("grounding_status") == "ungrounded":
        return True
    if directive.get("responsible_entity") is None:
        return True
    deadline_raw = directive.get("deadline_raw")
    if isinstance(deadline_raw, str) and deadline_raw.strip() and directive.get("deadline_resolved") is None:
        return True
    return False


def _normalize_match_text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", value.strip().lower()).strip(" .;")


def _merge_repaired_directives(
    directives: list[dict[str, Any]],
    failing_directives: list[dict[str, Any]],
    repaired_list: list[dict[str, Any]],
    *,
    is_empty_order: bool,
) -> tuple[list[dict[str, Any]], set[str], bool]:
    """Merge targeted-repair results into the directive list."""
    if not repaired_list:
        return directives, set(), False

    if is_empty_order:
        merged = [dict(item) for item in repaired_list]
        return merged, set(), bool(merged)

    merged = [dict(d) for d in directives]
    code_to_idx = {
        (d.get("directive_code") or f"DIR-{idx + 1}"): idx
        for idx, d in enumerate(merged)
    }
    failing_codes = [
        (d.get("directive_code") or "")
        for d in failing_directives
        if (d.get("directive_code") or "") in code_to_idx
    ]
    matched_failing: set[str] = set()
    replaced_codes: set[str] = set()

    for item in repaired_list:
        item_dict = dict(item)
        item_code = str(item_dict.get("directive_code") or "").strip()
        target_code: Optional[str] = None

        if item_code and item_code in code_to_idx:
            target_code = item_code
        else:
            unmatched = [c for c in failing_codes if c not in matched_failing]
            item_text = _normalize_match_text(item_dict.get("directive_text"))
            best_score = 0.0
            best_code: Optional[str] = None
            for code in unmatched:
                orig_text = _normalize_match_text(merged[code_to_idx[code]].get("directive_text"))
                if item_text and orig_text:
                    score = difflib.SequenceMatcher(None, item_text, orig_text).ratio()
                    if score > best_score:
                        best_score = score
                        best_code = code
            if best_code is not None and best_score >= 0.55:
                target_code = best_code
            elif len(unmatched) == 1 and len(repaired_list) == 1:
                target_code = unmatched[0]

        if target_code is None:
            continue

        item_dict["directive_code"] = target_code
        item_dict.pop("grounding_status", None)
        item_dict.pop("grounding_note", None)
        merged[code_to_idx[target_code]] = item_dict
        matched_failing.add(target_code)
        replaced_codes.add(target_code)

    return merged, replaced_codes, bool(replaced_codes)


def execute_ingestion_job(
    job_id: str,
    *,
    absolute_pdf_path: str,
    relative_pdf_path: str,
    source: str,
    pdf_filename: str,
    pdf_sha256: Optional[str] = None,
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
    tokens_in = 0
    tokens_out = 0
    model_used = settings.gemini_model

    try:
        resolved_sha256 = pdf_sha256
        if resolved_sha256 is None and Path(absolute_pdf_path).is_file():
            resolved_sha256 = compute_file_sha256(Path(absolute_pdf_path))

        # Stage 1: Inspect PDF & detect scanned vs digital text
        _update_job(
            job_id,
            status="running",
            stage="reading_pdf",
            progress_pct=18,
            message="Reading PDF pages and checking text layer...",
            pdf_sha256=resolved_sha256,
        )
        inspection = inspect_pdf(absolute_pdf_path)

        # Stage 2: Extract structured directives via Gemini
        mode_label = (
            "native multimodal PDF"
            if inspection.is_scanned
            else f"{inspection.pages_extracted}/{inspection.page_count} text pages"
        )
        _update_job(
            job_id,
            stage="extracting",
            progress_pct=42,
            message=f"Extracting directives with {settings.gemini_model} ({mode_label})...",
            extraction_mode="native_pdf" if inspection.is_scanned else "text",
            truncated=inspection.truncated,
        )
        raw_extraction = run_extraction(absolute_pdf_path, inspection=inspection)

        tokens_in += int(raw_extraction.get("tokens_in") or 0)
        tokens_out += int(raw_extraction.get("tokens_out") or 0)
        model_used = raw_extraction.get("model_used") or settings.gemini_model
        extraction_mode = raw_extraction.get("extraction_mode") or "text"
        truncated = bool(raw_extraction.get("truncated", inspection.truncated))

        # Stage 3: Deterministic normalization
        _update_job(
            job_id,
            stage="normalizing",
            progress_pct=62,
            message="Normalizing government entities and resolving deadlines...",
            model_used=model_used,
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
        normalized_data["pdf_sha256"] = resolved_sha256
        normalized_data["truncated"] = truncated

        # Stage 4: Deterministic quote & source-page grounding check
        _update_job(
            job_id,
            stage="verifying_quotes",
            progress_pct=74,
            message="Grounding extracted quotes against real PDF pages...",
        )
        pages_text = raw_extraction.get("pages_text") or inspection.pages_text
        page_numbers: Optional[list[int]] = None
        if inspection.pages and len(inspection.pages) == len(pages_text):
            page_numbers = [p.page_number for p in inspection.pages]

        directives = normalized_data.get("directives") or []
        vision_pages = (
            raw_extraction["assigned_vision_pages"]
            if "assigned_vision_pages" in raw_extraction
            else (
                getattr(inspection, "vision_pages", None)
                if extraction_mode == "hybrid"
                else None
            )
        )
        grounding = ground_directives_against_pdf(
            directives,
            pages_text=pages_text,
            extraction_mode=extraction_mode,
            page_numbers=page_numbers,
            vision_pages=vision_pages,
        )

        # Stage 4.5: Targeted self-repair pass (at most once)
        is_empty_order = False
        failing_directives: list[dict[str, Any]] = []
        if not directives:
            tail_source = inspection.pages_text[-2:] if inspection.pages_text else pages_text[-2:]
            tail_text = "\n".join(tail_source)
            if not _DISMISSAL_RE.search(tail_text):
                is_empty_order = True
        else:
            failing_directives = [d for d in directives if _directive_needs_repair(d)]

        repaired_directives = 0
        if is_empty_order or failing_directives:
            _update_job(
                job_id,
                stage="repairing",
                progress_pct=78,
                message="Re-verifying flagged directives against source PDF...",
                quotes_verified=grounding.verified,
                quotes_relocated=grounding.relocated,
                quotes_ungrounded=grounding.ungrounded,
            )
            original_snapshots = {
                (d.get("directive_code") or f"DIR-{idx + 1}"): copy.deepcopy(d)
                for idx, d in enumerate(directives)
            }
            orig_raw_by_code = {
                code: snap.get("responsible_entity_raw")
                for code, snap in original_snapshots.items()
            }
            try:
                repair_result = run_targeted_repair(
                    absolute_pdf_path,
                    pages_text=pages_text,
                    failed_directives=failing_directives,
                    is_empty_order=is_empty_order,
                    inspection=inspection,
                )
            except Exception as repair_exc:
                tokens_in += int(getattr(repair_exc, "tokens_in", 0) or 0)
                tokens_out += int(getattr(repair_exc, "tokens_out", 0) or 0)
                logger.warning(
                    "Targeted repair pass failed for job %s; continuing with initial extraction: %s",
                    job_id,
                    repair_exc,
                )
                repair_result = {"repaired": [], "model_used": "", "tokens_in": 0, "tokens_out": 0}

            tokens_in += int(repair_result.get("tokens_in") or 0)
            tokens_out += int(repair_result.get("tokens_out") or 0)

            merged, replaced_codes, did_change = _merge_repaired_directives(
                directives,
                failing_directives,
                repair_result.get("repaired") or [],
                is_empty_order=is_empty_order,
            )
            if did_change:
                normalized_data = normalize_extraction(
                    {**normalized_data, "directives": merged},
                    source=source,
                    fallback_case_number=fallback_case_number,
                    fallback_court=fallback_court,
                    fallback_date_of_order=fallback_date_of_order,
                    pdf_filename=pdf_filename,
                )
                normalized_data["pdf_path"] = relative_pdf_path
                normalized_data["pdf_sha256"] = resolved_sha256
                normalized_data["truncated"] = truncated
                directives = normalized_data.get("directives") or []
                if not is_empty_order:
                    for d in directives:
                        code = d.get("directive_code")
                        if code and code not in replaced_codes and code in orig_raw_by_code:
                            d["responsible_entity_raw"] = orig_raw_by_code[code]

                grounding = ground_directives_against_pdf(
                    directives,
                    pages_text=pages_text,
                    extraction_mode=extraction_mode,
                    page_numbers=page_numbers,
                    vision_pages=vision_pages,
                )
                if is_empty_order:
                    repaired_directives = len(directives)
                else:
                    rolled_back = False
                    repaired_directives = 0
                    for idx, d in enumerate(directives):
                        code = d.get("directive_code")
                        if not code or code not in replaced_codes:
                            continue
                        old_dir = original_snapshots.get(code)
                        if old_dir is None:
                            continue

                        old_status = old_dir.get("grounding_status")
                        new_status = d.get("grounding_status")
                        old_rank = _GROUNDING_RANK.get(old_status, -1)
                        new_rank = _GROUNDING_RANK.get(new_status, -1)

                        metadata_fixed = _fixed_metadata_gap(old_dir, d)
                        keep_replacement = (
                            new_rank > old_rank
                            or (new_rank == old_rank and metadata_fixed)
                        )
                        if keep_replacement:
                            if (
                                old_status == "ungrounded"
                                and new_status in ("verified", "relocated")
                            ) or metadata_fixed:
                                repaired_directives += 1
                        else:
                            directives[idx] = old_dir
                            rolled_back = True

                    if rolled_back:
                        normalized_data["directives"] = directives
                        grounding = _recompute_grounding_stats(directives)

        # Post-grounding/repair cleanup: nullify any source_page still outside 1..page_count
        page_count = normalized_data.get("page_count") or inspection.page_count
        if isinstance(page_count, int) and not isinstance(page_count, bool) and page_count >= 1:
            for d in directives:
                sp = d.get("source_page")
                if sp is not None and (isinstance(sp, bool) or not isinstance(sp, int) or sp < 1 or sp > page_count):
                    d["source_page"] = None
                    d["ambiguity_flag"] = True
                    existing_reason = (d.get("ambiguity_reason") or "").strip()
                    if "outside document range" not in existing_reason:
                        reason = f"Source page '{sp}' is outside document range (1-{page_count})."
                        d["ambiguity_reason"] = f"{existing_reason} {reason}".strip()

        # Stage 5: Parallel compliance action plan generation
        directives_count = len(directives)
        _update_job(
            job_id,
            stage="planning",
            progress_pct=84,
            message=f"Generating action plans for {directives_count} directive(s) in parallel...",
            directives_found=directives_count,
            quotes_verified=grounding.verified,
            quotes_relocated=grounding.relocated,
            quotes_ungrounded=grounding.ungrounded,
            repaired_directives=repaired_directives,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
        )
        action_plans = generate_action_plans_for_case(normalized_data)
        for plan in action_plans:
            tokens_in += int(plan.get("tokens_in") or 0)
            tokens_out += int(plan.get("tokens_out") or 0)

        fallback_plans = sum(1 for p in action_plans if p.get("generation_source") == "fallback")
        warnings_count = (
            grounding.ungrounded
            + sum(1 for d in directives if d.get("ambiguity_flag"))
            + fallback_plans
        )
        final_status = (
            "completed_with_warnings"
            if (grounding.ungrounded > 0 or fallback_plans > 0 or truncated)
            else "completed"
        )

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
        summary_label = (
            f"Ready with warnings: {case_number} ({directives_count} directive(s), {warnings_count} warning(s))"
            if final_status == "completed_with_warnings"
            else f"Ready for human review: {case_number} ({directives_count} directive(s))"
        )
        _update_job(
            job_id,
            status=final_status,
            stage="completed",
            progress_pct=100,
            case_id=case_id,
            message=summary_label,
            model_used=model_used,
            extraction_mode=extraction_mode,
            directives_found=directives_count,
            quotes_verified=grounding.verified,
            quotes_relocated=grounding.relocated,
            quotes_ungrounded=grounding.ungrounded,
            fallback_plans=fallback_plans,
            repaired_directives=repaired_directives,
            warnings_count=warnings_count,
            truncated=truncated,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            duration_seconds=duration,
            completed_at=datetime.now(timezone.utc),
        )
    except (PDFParseError, ExtractionConfigError, ExtractionError, Exception) as exc:
        duration = round(time.perf_counter() - started, 2)
        logger.exception("Ingestion job %s failed", job_id)
        failed_model = getattr(exc, "model_used", None)
        if failed_model:
            model_used = failed_model
        exc_tokens_in = int(getattr(exc, "tokens_in", 0) or 0)
        exc_tokens_out = int(getattr(exc, "tokens_out", 0) or 0)
        if exc_tokens_in:
            tokens_in += exc_tokens_in
        if exc_tokens_out:
            tokens_out += exc_tokens_out

        extra_fields: dict[str, Any] = {}
        if cleanup_on_failure:
            path = Path(absolute_pdf_path)
            if path.exists():
                try:
                    path.unlink()
                    extra_fields["pdf_path"] = ""
                except OSError:
                    logger.warning("Failed to clean up temp upload %s", path)

        _update_job(
            job_id,
            status="failed",
            stage="failed",
            error_message=str(exc),
            message=f"Pipeline failed: {exc}",
            model_used=model_used,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            duration_seconds=duration,
            completed_at=datetime.now(timezone.utc),
            **extra_fields,
        )
