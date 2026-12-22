from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import pymupdf
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from core.config import BACKEND_DIR, get_settings, reset_settings_cache
from db import database
from main import create_app


def _make_sample_pdf(path: Path, text: str) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    doc.save(str(path))
    doc.close()


def _fake_extraction(
    case_number: str,
    deadline_raw: str,
    *,
    appeal_flag: bool = False,
    page_text: str = "Complete compliance immediately.",
    source_quote: str = "Complete compliance immediately",
    claimed_page: int = 1,
):
    return {
        "case_id": case_number,
        "court": "Karnataka High Court",
        "date_of_order": date.today().isoformat(),
        "page_count": 1,
        "pages_text": [page_text],
        "truncated": False,
        "extraction_mode": "text",
        "model_used": "gemini-3.5-flash-lite",
        "tokens_in": 1200,
        "tokens_out": 240,
        "directives": [
            {
                "directive_text": f"Complete compliance for {case_number} immediately.",
                "responsible_entity": "BBMP",
                "deadline_raw": deadline_raw,
                "deadline_resolved": None,
                "appeal_flag": appeal_flag,
                "ambiguity_flag": False,
                "ambiguity_reason": None,
                "source_page": claimed_page,
                "source_quote": source_quote,
                "confidence": {
                    "directive_text": 0.94,
                    "responsible_entity": 0.92,
                    "deadline": 0.85,
                    "overall": 0.91,
                },
            }
        ],
    }


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_adhikar.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    uploads = tmp_path / "uploads"
    uploads.mkdir()

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("AUTO_CREATE_TABLES", "false")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-for-mocked-pipeline")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-helium")
    monkeypatch.setenv("RESEND_API_KEY", "")
    reset_settings_cache()

    settings = get_settings()
    settings.upload_dir = uploads

    # Verify full migration chain (0001 -> 0002 -> base -> 0002)
    alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(alembic_cfg, "head")
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")

    database.reconfigure_database(db_url)
    app = create_app()
    with TestClient(app) as tc:
        yield tc, tmp_path, uploads

    database.engine.dispose()
    reset_settings_cache()


def _fallback_plan(*_args, **_kwargs):
    return {
        "action": "Execute directive compliance.",
        "department": "Bruhat Bengaluru Mahanagara Palike",
        "timeline_days": 2,
        "nature": "administrative",
        "appeal_consideration": "No active appeal",
        "compliance_steps": [
            "Step 1: Verify directive",
            "Step 2: Assign officer",
            "Step 3: Submit compliance report",
        ],
        "generation_source": "llm",
        "generation_time_seconds": 0.42,
        "tokens_in": 150,
        "tokens_out": 90,
    }


def test_health_and_mock_cis_list(client):
    tc, _, _ = client
    health = tc.get("/api/health")
    assert health.status_code == 200
    body = health.json()
    assert body["database"] == "connected"
    assert body["gemini_configured"] is True
    assert body["gemini_model"] == "gemini-helium"

    mock_res = tc.get("/api/mock-cis/cases")
    assert mock_res.status_code == 200
    cases = mock_res.json()["cases"]
    assert {c["id"] for c in cases} == {
        "WP-1234-2024",
        "PIL-56-2023",
        "WA-890-2024",
        "WP-445-2024",
    }
    assert all(c["page_count"] and c["page_count"] > 0 for c in cases)


def test_upload_security_validation_and_missing_key(client, monkeypatch: pytest.MonkeyPatch):
    tc, tmp_path, uploads = client

    r1 = tc.post(
        "/api/cases/upload",
        files={"file": ("notes.txt", b"hello world", "text/plain")},
    )
    assert r1.status_code == 400

    r2 = tc.post(
        "/api/cases/upload",
        files={"file": ("../../evil.pdf", b"NOT A PDF", "application/pdf")},
    )
    assert r2.status_code == 400
    assert list(uploads.iterdir()) == []

    # Real PDF with path-traversal filename returns 202 queued job and sanitizes name
    pdf_text = "HIGH COURT OF KARNATAKA. WP-999-2026. The BBMP shall complete compliance immediately."
    pdf_path = tmp_path / "good.pdf"
    _make_sample_pdf(pdf_path, pdf_text)

    with patch(
        "services.job_service.run_extraction",
        return_value=_fake_extraction("WP-999-2026", "within 3 days", page_text=pdf_text),
    ), patch("services.action_plan_service.generate_action_plan", side_effect=_fallback_plan):
        r3 = tc.post(
            "/api/cases/upload",
            files={"file": ("../../traversal_order.pdf", pdf_path.read_bytes(), "application/pdf")},
        )
    assert r3.status_code == 202, r3.text
    job_id = r3.json()["job_id"]
    job = tc.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == "completed"
    assert job["stage"] == "completed"
    assert job["progress_pct"] == 100
    assert job["quotes_verified"] == 1
    assert job["tokens_in"] == 1350
    assert job["tokens_out"] == 330

    uploaded_files = list(uploads.iterdir())
    assert len(uploaded_files) == 1
    assert "traversal" not in uploaded_files[0].name
    assert job["pdf_filename"] == "traversal_order.pdf"


def test_async_multi_case_hitl_gate_grounding_urgency_and_alerts(client):
    tc, tmp_path, uploads = client

    soon_deadline = (date.today() + timedelta(days=2)).isoformat()
    overdue_deadline = (date.today() - timedelta(days=3)).isoformat()

    text1 = "Order A: BBMP shall complete compliance immediately on drainage desilting in Bengaluru."
    text2 = "Order B: BBMP directive stayed under active writ appeal until further orders."
    pdf1 = tmp_path / "case_a.pdf"
    pdf2 = tmp_path / "case_b.pdf"
    _make_sample_pdf(pdf1, text1)
    _make_sample_pdf(pdf2, text2)

    with patch(
        "services.job_service.run_extraction",
        return_value=_fake_extraction(
            "WP-101-2026",
            soon_deadline,
            appeal_flag=False,
            page_text=text1,
            source_quote="BBMP shall complete compliance immediately",
        ),
    ), patch("services.action_plan_service.generate_action_plan", side_effect=_fallback_plan):
        res1 = tc.post(
            "/api/cases/upload",
            files={"file": ("order_a.pdf", pdf1.read_bytes(), "application/pdf")},
        )
    assert res1.status_code == 202
    job1 = tc.get(f"/api/jobs/{res1.json()['job_id']}").json()
    assert job1["status"] == "completed"
    case1_id = job1["case_id"]

    # Case 2 has an ungrounded quote -> job records it & review flags ambiguity
    with patch(
        "services.job_service.run_extraction",
        return_value=_fake_extraction(
            "WP-102-2026",
            overdue_deadline,
            appeal_flag=True,
            page_text=text2,
            source_quote="invented non-existent quote from hallucination",
        ),
    ), patch("services.action_plan_service.generate_action_plan", side_effect=_fallback_plan):
        res2 = tc.post(
            "/api/cases/upload",
            files={"file": ("order_b.pdf", pdf2.read_bytes(), "application/pdf")},
        )
    assert res2.status_code == 202
    job2 = tc.get(f"/api/jobs/{res2.json()['job_id']}").json()
    assert job2["status"] == "completed"
    assert job2["quotes_ungrounded"] == 1
    case2_id = job2["case_id"]

    # Both cases coexist
    assert tc.get("/api/cases").json()["total"] == 2
    assert tc.get("/api/jobs").json()["total"] == 2

    # Real PDF stream works
    pdf_stream = tc.get(f"/api/cases/{case1_id}/pdf")
    assert pdf_stream.status_code == 200
    assert pdf_stream.headers["content-type"] == "application/pdf"
    assert pdf_stream.content.startswith(b"%PDF-")

    # STRICT HITL GATE
    dash_before = tc.get("/api/dashboard").json()
    assert dash_before["total"] == 0
    assert dash_before["summary"]["pending_review_cases"] == 2

    review1 = tc.get(f"/api/review/{case1_id}").json()
    dir1 = review1["directives"][0]
    dir1_id = dir1["id"]
    assert dir1["grounding_status"] == "verified"
    assert dir1["deadline_raw"] == soon_deadline
    assert dir1["responsible_entity"] == "Bruhat Bengaluru Mahanagara Palike"

    review2 = tc.get(f"/api/review/{case2_id}").json()
    dir2 = review2["directives"][0]
    dir2_id = dir2["id"]
    assert dir2["grounding_status"] == "ungrounded"
    assert dir2["ambiguity_flag"] is True

    # Unverified compliance status update blocked with 409
    assert tc.patch(f"/api/dashboard/{dir1_id}/status", json={"status": "complied"}).status_code == 409
    assert tc.patch(f"/api/review/{dir1_id}/reject", json={"rejection_reason": "  "}).status_code == 422
    assert tc.patch(
        f"/api/review/{dir1_id}/edit",
        json={"corrected_value": {"deadline": "2024-02-31"}},
    ).status_code == 422

    # Approve both directives
    assert tc.patch(f"/api/review/{dir1_id}/approve", json={"reviewer_id": "judge_a"}).status_code == 200
    assert tc.patch(f"/api/review/{dir2_id}/approve", json={"reviewer_id": "judge_b"}).status_code == 200

    dash_after = tc.get("/api/dashboard").json()
    by_case = {r["case_number"]: r for r in dash_after["directives"]}
    assert by_case["WP-101-2026"]["urgency"] == "critical"
    assert by_case["WP-102-2026"]["urgency"] == "frozen"

    # Alerts exclude frozen/appealed WP-102 and deduplicate same-day UTC runs
    alert_run1 = tc.post("/api/alerts/run").json()
    assert alert_run1["targets_found"] == 1
    assert alert_run1["alerts_simulated"] == 1
    assert tc.post("/api/alerts/run").json()["skipped_already_sent"] == 1

    # Compliance update + persistent reset + audit trail
    assert tc.patch(f"/api/dashboard/{dir1_id}/status", json={"status": "complied"}).status_code == 200
    assert tc.get("/api/dashboard").json()["summary"]["complied"] == 1
    assert tc.patch(f"/api/review/{dir1_id}/reset", json={"reviewer_id": "supervisor"}).status_code == 200
    assert tc.get("/api/dashboard").json()["total"] == 1

    logs = tc.get(f"/api/review/directive/{dir1_id}/logs").json()["logs"]
    actions = [l["action"] for l in logs]
    assert {"approved", "status_update:complied", "reset"}.issubset(set(actions))

    # Deleting Case 1 cascades DB rows and removes uploaded PDF
    assert tc.delete(f"/api/cases/{case1_id}").status_code == 200
    assert len(list(uploads.iterdir())) == 1
    assert tc.get(f"/api/cases/{case1_id}").status_code == 404


def test_extraction_model_fallback_chain():
    from types import SimpleNamespace
    from services.extraction_service import build_model_chain, is_fallback_worthy_error

    chain = build_model_chain(
        "gemini-helium",
        ["gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-helium"],
    )
    assert chain == [
        "gemini-helium",
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash-lite",
    ]
    assert is_fallback_worthy_error(SimpleNamespace(code=429)) is True
    assert is_fallback_worthy_error(RuntimeError("RESOURCE_EXHAUSTED quota exceeded")) is True
    assert is_fallback_worthy_error(RuntimeError("404 model not found")) is True
    assert is_fallback_worthy_error(ValueError("bad json schema field")) is False


def test_migration_0003_columns_and_sqlite_busy_timeout(tmp_path: Path):
    from sqlalchemy import inspect, text

    from core.config import Settings

    # 1. Verify Settings defaults & list helper for pipeline v3
    cfg = Settings(_env_file=None)
    assert cfg.gemini_plan_fallback_models == "gemini-3.6-flash"
    assert cfg.gemini_plan_fallback_models_list == ["gemini-3.6-flash"]
    assert cfg.plan_max_concurrency == 2
    assert cfg.plan_min_interval_seconds == 0.5
    assert cfg.chunk_page_size == 25
    assert cfg.chunk_overlap_pages == 3
    assert cfg.tail_pass_pages == 20
    assert cfg.max_vision_pages == 12
    assert cfg.llm_timeout_seconds == 120.0
    assert cfg.plan_timeout_seconds == 60.0

    # 2. Verify full Alembic upgrade -> downgrade -> upgrade on temp SQLite DB
    db_file = tmp_path / "test_mig_0003.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(alembic_cfg, "head")
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")

    engine = database.create_db_engine(db_url)
    try:
        # Verify SQLite PRAGMAs including busy_timeout=15000
        with engine.connect() as conn:
            busy_timeout = conn.execute(text("PRAGMA busy_timeout")).scalar()
            foreign_keys = conn.execute(text("PRAGMA foreign_keys")).scalar()
            journal_mode = conn.execute(text("PRAGMA journal_mode")).scalar()
        assert busy_timeout == 15000
        assert foreign_keys == 1
        assert str(journal_mode).lower() == "wal"

        inspector = inspect(engine)
        cases_cols = {c["name"]: c for c in inspector.get_columns("cases")}
        assert "pdf_sha256" in cases_cols
        assert "truncated" in cases_cols
        assert cases_cols["truncated"]["nullable"] is False
        cases_indexes = {idx["name"] for idx in inspector.get_indexes("cases")}
        assert "ix_cases_pdf_sha256" in cases_indexes

        directives_cols = {c["name"]: c for c in inspector.get_columns("directives")}
        assert "responsible_entities" in directives_cols
        assert "directive_kind" in directives_cols
        assert "deadline_anchor" in directives_cols
        directives_indexes = {idx["name"] for idx in inspector.get_indexes("directives")}
        assert "ix_directives_directive_kind" in directives_indexes

        action_plans_cols = {c["name"]: c for c in inspector.get_columns("action_plans")}
        assert "model_used" in action_plans_cols
        assert "tokens_in" in action_plans_cols
        assert "tokens_out" in action_plans_cols
        assert action_plans_cols["tokens_in"]["nullable"] is False
        assert action_plans_cols["tokens_out"]["nullable"] is False

        jobs_cols = {c["name"]: c for c in inspector.get_columns("ingestion_jobs")}
        assert "pdf_sha256" in jobs_cols
        assert "fallback_plans" in jobs_cols
        assert "repaired_directives" in jobs_cols
        assert "warnings_count" in jobs_cols
        assert jobs_cols["fallback_plans"]["nullable"] is False
        assert jobs_cols["repaired_directives"]["nullable"] is False
        assert jobs_cols["warnings_count"]["nullable"] is False
        jobs_indexes = {idx["name"] for idx in inspector.get_indexes("ingestion_jobs")}
        assert "ix_ingestion_jobs_pdf_sha256" in jobs_indexes

        # 3. Verify SQLAlchemy ORM models expose all new columns
        from db.models_sql import ActionPlan, Case, Directive, IngestionJob

        for attr in ("pdf_sha256", "truncated"):
            assert hasattr(Case, attr)
        for attr in ("responsible_entities", "directive_kind", "deadline_anchor"):
            assert hasattr(Directive, attr)
        for attr in ("model_used", "tokens_in", "tokens_out"):
            assert hasattr(ActionPlan, attr)
        for attr in ("pdf_sha256", "fallback_plans", "repaired_directives", "warnings_count"):
            assert hasattr(IngestionJob, attr)
    finally:
        engine.dispose()
