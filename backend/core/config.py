from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    """Typed application settings loaded from backend/.env and environment."""

    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    database_url: str = Field(
        default_factory=lambda: f"sqlite:///{(BACKEND_DIR / 'adhikarai.db').as_posix()}"
    )
    auto_create_tables: bool = False

    gemini_api_key: Optional[str] = None
    # Highest free-tier model for complex legal extraction (GA Dec 2026; 1M context).
    gemini_model: str = "gemini-helium"
    # Fast high-throughput free-tier model for parallel action plan generation.
    gemini_plan_model: str = "gemini-3.5-flash-lite"
    # Plan fallback chain (never escalate plan calls into Helium/Hydrogen).
    gemini_plan_fallback_models: str = "gemini-3.6-flash"
    # Comma-separated fallback chain tried automatically on 429/404/503 errors.
    gemini_fallback_models: str = "gemini-4-hydrogen,gemini-3.8-flash,gemini-3.6-flash,gemini-3.5-flash-lite"
    # Use MEDIUM for extraction (avoid MINIMAL on Helium to keep factual grounding sharp).
    gemini_extraction_thinking_level: str = "medium"
    gemini_plan_thinking_level: str = "minimal"
    action_plan_max_workers: int = 4
    plan_max_concurrency: int = 2
    plan_min_interval_seconds: float = 0.5
    chunk_page_size: int = 25
    chunk_overlap_pages: int = 3
    tail_pass_pages: int = 20
    max_vision_pages: int = 12
    llm_timeout_seconds: float = 120.0
    plan_timeout_seconds: float = 60.0

    resend_api_key: Optional[str] = None
    sender_email: str = "onboarding@resend.dev"
    demo_officer_email: str = "officer@example.com"

    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    max_upload_mb: int = 25
    # gemini-3.5-flash-lite supports 1M input tokens, so even long High Court
    # judgments (e.g. 76-page case3.pdf) fit comfortably without dropping orders.
    max_pdf_pages: int = 120
    max_extraction_chars: int = 600_000
    alert_window_days: int = 7

    upload_dir: Path = Field(default_factory=lambda: BACKEND_DIR / "uploads")
    mock_pdfs_dir: Path = Field(default_factory=lambda: BACKEND_DIR / "mock_pdfs")

    @property
    def resolved_database_url(self) -> str:
        url = (self.database_url or "").strip()
        if not url:
            return f"sqlite:///{(BACKEND_DIR / 'adhikarai.db').as_posix()}"
        if url.startswith("postgres://"):
            return "postgresql+psycopg2://" + url[len("postgres://") :]
        if url.startswith("postgresql://"):
            return "postgresql+psycopg2://" + url[len("postgresql://") :]
        if url.startswith("sqlite:///./"):
            rel = url[len("sqlite:///./") :]
            return f"sqlite:///{(BACKEND_DIR / rel).as_posix()}"
        return url

    @property
    def is_sqlite(self) -> bool:
        return self.resolved_database_url.startswith("sqlite")

    @property
    def cors_origins_list(self) -> list[str]:
        origins = [o.strip() for o in self.cors_origins.split(",") if o.strip()]
        return origins or ["http://localhost:3000", "http://127.0.0.1:3000"]

    @property
    def gemini_fallback_models_list(self) -> list[str]:
        return [m.strip() for m in self.gemini_fallback_models.split(",") if m.strip()]

    @property
    def gemini_plan_fallback_models_list(self) -> list[str]:
        return [m.strip() for m in self.gemini_plan_fallback_models.split(",") if m.strip()]

    @property
    def max_upload_bytes(self) -> int:
        return max(1, self.max_upload_mb) * 1024 * 1024

    def ensure_directories(self) -> None:
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.mock_pdfs_dir.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
