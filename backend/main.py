"""AdhikarAI FastAPI application entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import OperationalError, ProgrammingError

from core.config import get_settings
from db.database import check_db_connection, init_db
from routes.alert_routes import router as alert_router
from routes.cases_routes import router as cases_router
from routes.dashboard_routes import router as dashboard_router
from routes.ingestion_routes import router as ingestion_router
from routes.review_routes import router as review_router
from services.job_service import recover_orphaned_jobs

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    settings.ensure_directories()
    if settings.auto_create_tables:
        init_db()
    try:
        recovered = recover_orphaned_jobs()
        if recovered:
            logger.warning(
                "Recovered %d orphaned ingestion job(s) left queued/running on restart.",
                recovered,
            )
    except (OperationalError, ProgrammingError) as exc:
        logger.warning("Skipping orphaned job recovery (database schema not ready): %s", exc)
    yield


def create_app() -> FastAPI:
    settings = get_settings()

    application = FastAPI(
        title="AdhikarAI — Judicial Compliance API",
        description=(
            "Multi-case judicial compliance pipeline: PDF ingestion, Gemini structured "
            "extraction, deterministic normalization, action plan generation, human-in-the-loop "
            "review, trusted dashboard, and deadline alerts."
        ),
        version="2.0.0",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    application.include_router(ingestion_router)
    application.include_router(cases_router)
    application.include_router(review_router)
    application.include_router(dashboard_router)
    application.include_router(alert_router)

    @application.get("/")
    def home():
        return {
            "service": "AdhikarAI API",
            "version": "2.0.0",
            "docs": "/docs",
        }

    @application.get("/api/health")
    def health():
        current = get_settings()
        db_ok = check_db_connection()
        return {
            "status": "ok" if db_ok else "degraded",
            "database": "connected" if db_ok else "unavailable",
            "database_dialect": "sqlite" if current.is_sqlite else "postgresql",
            "gemini_configured": bool(current.gemini_api_key),
            "gemini_model": current.gemini_model,
            "gemini_plan_model": current.gemini_plan_model,
            "gemini_fallback_models": current.gemini_fallback_models_list,
            "gemini_extraction_thinking_level": current.gemini_extraction_thinking_level,
            "gemini_plan_thinking_level": current.gemini_plan_thinking_level,
            "email_configured": bool(current.resend_api_key),
        }

    return application


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8001, reload=True)
