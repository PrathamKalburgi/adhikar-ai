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

    # Case 2 has an ungrounded quote -> triggers repair once, stays ungrounded, finishes with warnings
    with patch(
        "services.job_service.run_extraction",
        return_value=_fake_extraction(
            "WP-102-2026",
            overdue_deadline,
            appeal_flag=True,
            page_text=text2,
            source_quote="invented non-existent quote from hallucination",
        ),
    ), patch(
        "services.job_service.run_targeted_repair",
        return_value={"repaired": [], "model_used": "gemini-3.5-flash-lite", "tokens_in": 200, "tokens_out": 50},
    ) as repair_mock, patch("services.action_plan_service.generate_action_plan", side_effect=_fallback_plan):
        res2 = tc.post(
            "/api/cases/upload",
            files={"file": ("order_b.pdf", pdf2.read_bytes(), "application/pdf")},
        )
    assert res2.status_code == 202
    assert repair_mock.call_count == 1
    job2 = tc.get(f"/api/jobs/{res2.json()['job_id']}").json()
    assert job2["status"] == "completed_with_warnings"
    assert job2["quotes_ungrounded"] == 1
    assert job2["repaired_directives"] == 0
    assert job2["warnings_count"] >= 1
    assert job2["tokens_in"] == 1550
    assert job2["tokens_out"] == 380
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


def test_recover_orphaned_jobs_marks_stale_jobs_failed(client):
    tc, _, _ = client
    from db.models_sql import IngestionJob
    from services.job_service import recover_orphaned_jobs

    db = database.SessionLocal()
    try:
        db.add_all(
            [
                IngestionJob(
                    id="job-orphan-queued",
                    source="upload",
                    pdf_path="uploads/q.pdf",
                    pdf_filename="q.pdf",
                    status="queued",
                    stage="queued",
                    progress_pct=5,
                ),
                IngestionJob(
                    id="job-orphan-running",
                    source="mock_api",
                    pdf_path="mock_pdfs/case1.pdf",
                    pdf_filename="case1.pdf",
                    status="running",
                    stage="extracting",
                    progress_pct=42,
                ),
                IngestionJob(
                    id="job-already-done",
                    source="upload",
                    pdf_path="uploads/done.pdf",
                    pdf_filename="done.pdf",
                    status="completed",
                    stage="completed",
                    progress_pct=100,
                ),
            ]
        )
        db.commit()
    finally:
        db.close()

    count = recover_orphaned_jobs()
    assert count == 2

    q_job = tc.get("/api/jobs/job-orphan-queued").json()
    r_job = tc.get("/api/jobs/job-orphan-running").json()
    d_job = tc.get("/api/jobs/job-already-done").json()
    for orphan in (q_job, r_job):
        assert orphan["status"] == "failed"
        assert orphan["stage"] == "failed"
        assert orphan["error_message"] == "Interrupted by server restart"
        assert orphan["message"] == "Interrupted by server restart"
        assert orphan["completed_at"] is not None
    assert d_job["status"] == "completed"

    # Also verify app lifespan invokes startup orphan recovery automatically
    db = database.SessionLocal()
    try:
        db.add(
            IngestionJob(
                id="job-lifespan-running",
                source="upload",
                pdf_path="uploads/life.pdf",
                pdf_filename="life.pdf",
                status="running",
                stage="planning",
                progress_pct=84,
            )
        )
        db.commit()
    finally:
        db.close()

    with TestClient(create_app()) as tc2:
        life_job = tc2.get("/api/jobs/job-lifespan-running").json()
    assert life_job["status"] == "failed"
    assert life_job["error_message"] == "Interrupted by server restart"


def test_upload_dedup_by_sha256_and_in_flight_job(client):
    tc, tmp_path, uploads = client
    from db.models_sql import IngestionJob
    from services.job_service import compute_file_sha256

    text_a = "WP-DEDUP-A: BBMP shall complete road repair immediately."
    pdf_a = tmp_path / "dedup_a.pdf"
    _make_sample_pdf(pdf_a, text_a)
    sha_a = compute_file_sha256(pdf_a)
    assert len(sha_a) == 64

    with patch(
        "services.job_service.run_extraction",
        return_value=_fake_extraction(
            "WP-DEDUP-A",
            "within 5 days",
            page_text=text_a,
            source_quote="BBMP shall complete road repair immediately",
        ),
    ), patch("services.action_plan_service.generate_action_plan", side_effect=_fallback_plan):
        first = tc.post(
            "/api/cases/upload",
            files={"file": ("first_name.pdf", pdf_a.read_bytes(), "application/pdf")},
        )
    assert first.status_code == 202
    first_job = tc.get(f"/api/jobs/{first.json()['job_id']}").json()
    assert first_job["status"] == "completed"
    assert first_job["pdf_sha256"] == sha_a
    first_case_id = first_job["case_id"]

    # Re-upload identical bytes under a different filename -> 200 already_exists, no temp leak
    dup = tc.post(
        "/api/cases/upload",
        files={"file": ("renamed_copy.pdf", pdf_a.read_bytes(), "application/pdf")},
    )
    assert dup.status_code == 200
    dup_body = dup.json()
    assert dup_body["status"] == "already_exists"
    assert dup_body["case_id"] == first_case_id
    assert dup_body["case_number"] == "WP-DEDUP-A"
    assert len(list(uploads.iterdir())) == 1

    # force=True bypasses dedup
    with patch(
        "services.job_service.run_extraction",
        return_value=_fake_extraction(
            "WP-DEDUP-A",
            "within 5 days",
            page_text=text_a,
            source_quote="BBMP shall complete road repair immediately",
        ),
    ), patch("services.action_plan_service.generate_action_plan", side_effect=_fallback_plan):
        forced = tc.post(
            "/api/cases/upload?force=true",
            files={"file": ("forced_copy.pdf", pdf_a.read_bytes(), "application/pdf")},
        )
    assert forced.status_code == 202
    assert len(list(uploads.iterdir())) == 2

    # In-flight job dedup on upload by SHA-256
    text_b = "WP-DEDUP-B: BWSSB shall restore water pipeline."
    pdf_b = tmp_path / "dedup_b.pdf"
    _make_sample_pdf(pdf_b, text_b)
    sha_b = compute_file_sha256(pdf_b)

    db = database.SessionLocal()
    try:
        db.add(
            IngestionJob(
                id="inflight-upload-b",
                source="upload",
                pdf_path="uploads/pending_b.pdf",
                pdf_filename="pending_b.pdf",
                pdf_sha256=sha_b,
                status="running",
                stage="extracting",
                progress_pct=42,
            )
        )
        db.commit()
    finally:
        db.close()

    queued_dup = tc.post(
        "/api/cases/upload",
        files={"file": ("other_b.pdf", pdf_b.read_bytes(), "application/pdf")},
    )
    assert queued_dup.status_code == 200
    queued_body = queued_dup.json()
    assert queued_body["status"] == "already_queued"
    assert queued_body["job_id"] == "inflight-upload-b"
    assert queued_body["stage"] == "extracting"
    assert queued_body["progress_pct"] == 42
    assert len(list(uploads.iterdir())) == 2

    # Mock CIS extract dedup against in-flight job by source_ref
    db = database.SessionLocal()
    try:
        db.add(
            IngestionJob(
                id="inflight-mock-1",
                source="mock_api",
                source_ref="WP-1234-2024",
                pdf_path="mock_pdfs/case1.pdf",
                pdf_filename="case1.pdf",
                status="queued",
                stage="queued",
                progress_pct=5,
            )
        )
        db.commit()
    finally:
        db.close()

    mock_dup = tc.post("/api/extract/WP-1234-2024")
    assert mock_dup.status_code == 200
    assert mock_dup.json()["status"] == "already_queued"
    assert mock_dup.json()["job_id"] == "inflight-mock-1"

    # Mock CIS extract dedup by sha256 matching an already-imported Case
    from db.models_sql import Case

    mock_pdf_path = get_settings().mock_pdfs_dir / "case2.pdf"
    mock_sha = compute_file_sha256(mock_pdf_path)
    db = database.SessionLocal()
    try:
        db.add(
            Case(
                case_number="DIFFERENT-NUMBER-2026",
                pdf_sha256=mock_sha,
                source="upload",
                status="pending_review",
            )
        )
        db.commit()
    finally:
        db.close()

    mock_sha_dup = tc.post("/api/extract/PIL-56-2023")
    assert mock_sha_dup.status_code == 200
    assert mock_sha_dup.json()["status"] == "already_exists"
    assert mock_sha_dup.json()["case_number"] == "DIFFERENT-NUMBER-2026"


def test_targeted_repair_recovers_ungrounded_quote_and_records_count(client):
    tc, tmp_path, uploads = client
    from services.extraction_service import ExtractionError

    # 1. Ungrounded quote + out-of-range source_page=99 recovered by targeted repair
    pdf_text = "ORDER: The BBMP shall clear stormwater drains within 7 days from today."
    pdf_path = tmp_path / "repair_ok.pdf"
    _make_sample_pdf(pdf_path, pdf_text)

    bad_extract = _fake_extraction(
        "WP-REPAIR-1",
        "within 7 days",
        page_text=pdf_text,
        source_quote="completely fabricated quote text here",
        claimed_page=99,
    )
    repaired_payload = {
        "repaired": [
            {
                "directive_code": "DIR-1",
                "directive_text": "Complete compliance for WP-REPAIR-1 immediately.",
                "responsible_entities": ["BBMP"],
                "responsible_entity": "BBMP",
                "directive_kind": "operative",
                "deadline_raw": "within 7 days",
                "appeal_flag": False,
                "ambiguity_flag": False,
                "ambiguity_reason": None,
                "source_page": 1,
                "source_quote": "The BBMP shall clear stormwater drains within 7 days",
                "confidence": {
                    "directive_text": 0.95,
                    "responsible_entity": 0.94,
                    "deadline": 0.90,
                    "overall": 0.93,
                },
            }
        ],
        "model_used": "gemini-3.6-flash",
        "tokens_in": 400,
        "tokens_out": 120,
    }

    with patch("services.job_service.run_extraction", return_value=bad_extract), patch(
        "services.job_service.run_targeted_repair", return_value=repaired_payload
    ) as repair_mock, patch("services.action_plan_service.generate_action_plan", side_effect=_fallback_plan):
        r = tc.post(
            "/api/cases/upload",
            files={"file": ("repair_ok.pdf", pdf_path.read_bytes(), "application/pdf")},
        )
    assert r.status_code == 202
    assert repair_mock.call_count == 1
    job = tc.get(f"/api/jobs/{r.json()['job_id']}").json()
    assert job["status"] == "completed"
    assert job["repaired_directives"] == 1
    assert job["quotes_verified"] == 1
    assert job["quotes_ungrounded"] == 0
    assert job["tokens_in"] == 1200 + 400 + 150
    assert job["tokens_out"] == 240 + 120 + 90
    case_review = tc.get(f"/api/review/{job['case_id']}").json()
    assert case_review["directives"][0]["source_page"] == 1
    assert case_review["directives"][0]["grounding_status"] == "verified"

    # 2. Still-out-of-range source_page after failed repair is nullified (keeping ambiguity_flag=True)
    pdf_oor = tmp_path / "oor.pdf"
    _make_sample_pdf(pdf_oor, "ORDER: BBMP shall file a status report.")
    with patch(
        "services.job_service.run_extraction",
        return_value=_fake_extraction(
            "WP-OOR-1",
            "within 7 days",
            page_text="ORDER: BBMP shall file a status report.",
            source_quote="missing quote never in pdf",
            claimed_page=99,
        ),
    ), patch(
        "services.job_service.run_targeted_repair",
        return_value={"repaired": [], "model_used": "gemini-3.5-flash-lite", "tokens_in": 10, "tokens_out": 5},
    ), patch(
        "services.action_plan_service.generate_action_plan",
        return_value={**_fallback_plan(), "generation_source": "fallback"},
    ):
        r_oor = tc.post(
            "/api/cases/upload",
            files={"file": ("oor.pdf", pdf_oor.read_bytes(), "application/pdf")},
        )
    assert r_oor.status_code == 202
    oor_job = tc.get(f"/api/jobs/{r_oor.json()['job_id']}").json()
    assert oor_job["status"] == "completed_with_warnings"
    assert oor_job["fallback_plans"] == 1
    assert oor_job["warnings_count"] >= 2
    oor_dir = tc.get(f"/api/review/{oor_job['case_id']}").json()["directives"][0]
    assert oor_dir["source_page"] is None
    assert oor_dir["ambiguity_flag"] is True
    assert oor_dir["ambiguity_reason"]

    # 3. Empty order (non-dismissal) triggers repair with is_empty_order=True
    empty_text = "ORDER: The Commissioner BBMP shall inspect all lakes in Bengaluru."
    pdf_empty = tmp_path / "empty_non_dismissal.pdf"
    _make_sample_pdf(pdf_empty, empty_text)
    empty_extract = {**_fake_extraction("WP-EMPTY-1", "within 5 days", page_text=empty_text), "directives": []}
    with patch("services.job_service.run_extraction", return_value=empty_extract), patch(
        "services.job_service.run_targeted_repair",
        return_value={
            "repaired": [
                {
                    "directive_text": "Inspect all lakes in Bengaluru.",
                    "responsible_entities": ["BBMP"],
                    "responsible_entity": "BBMP",
                    "directive_kind": "operative",
                    "deadline_raw": "within 5 days",
                    "appeal_flag": False,
                    "ambiguity_flag": False,
                    "ambiguity_reason": None,
                    "source_page": 1,
                    "source_quote": "Commissioner BBMP shall inspect all lakes in Bengaluru",
                    "confidence": {
                        "directive_text": 0.9,
                        "responsible_entity": 0.9,
                        "deadline": 0.85,
                        "overall": 0.88,
                    },
                }
            ],
            "model_used": "gemini-3.5-flash-lite",
            "tokens_in": 200,
            "tokens_out": 80,
        },
    ) as empty_repair_mock, patch("services.action_plan_service.generate_action_plan", side_effect=_fallback_plan):
        r_emp = tc.post(
            "/api/cases/upload",
            files={"file": ("empty_non_dismissal.pdf", pdf_empty.read_bytes(), "application/pdf")},
        )
    assert r_emp.status_code == 202
    assert empty_repair_mock.call_args.kwargs["is_empty_order"] is True
    emp_job = tc.get(f"/api/jobs/{r_emp.json()['job_id']}").json()
    assert emp_job["repaired_directives"] == 1
    assert emp_job["directives_found"] == 1

    # 4. Pure dismissal order with directives=[] skips repair
    dismiss_text = "The writ petition is hereby dismissed as withdrawn."
    pdf_dismiss = tmp_path / "dismissed.pdf"
    _make_sample_pdf(pdf_dismiss, dismiss_text)
    dismiss_extract = {**_fake_extraction("WP-DISMISS-1", "", page_text=dismiss_text), "directives": []}
    with patch("services.job_service.run_extraction", return_value=dismiss_extract), patch(
        "services.job_service.run_targeted_repair"
    ) as dismiss_repair_mock:
        r_dis = tc.post(
            "/api/cases/upload",
            files={"file": ("dismissed.pdf", pdf_dismiss.read_bytes(), "application/pdf")},
        )
    assert r_dis.status_code == 202
    assert dismiss_repair_mock.call_count == 0
    dis_job = tc.get(f"/api/jobs/{r_dis.json()['job_id']}").json()
    assert dis_job["status"] == "completed"
    assert dis_job["directives_found"] == 0

    # 5. Failure captures exc.tokens_in/out/model_used and clears pdf_path after temp unlink
    pdf_fail = tmp_path / "fail_case.pdf"
    _make_sample_pdf(pdf_fail, "ORDER: Sample failure test.")
    uploads_before = set(uploads.iterdir())
    err = ExtractionError("quota blown", tokens_in=55, tokens_out=12)
    err.model_used = "gemini-3.6-flash"
    with patch("services.job_service.run_extraction", side_effect=err):
        r_fail = tc.post(
            "/api/cases/upload",
            files={"file": ("fail_case.pdf", pdf_fail.read_bytes(), "application/pdf")},
        )
    assert r_fail.status_code == 202
    fail_id = r_fail.json()["job_id"]
    fail_job = tc.get(f"/api/jobs/{fail_id}").json()
    assert fail_job["status"] == "failed"
    assert fail_job["model_used"] == "gemini-3.6-flash"
    assert fail_job["tokens_in"] == 55
    assert fail_job["tokens_out"] == 12
    assert set(uploads.iterdir()) == uploads_before
    db = database.SessionLocal()
    try:
        orm_job = db.query(database.Base.metadata.tables["ingestion_jobs"]).filter_by(id=fail_id).first()
        assert orm_job is not None
        assert orm_job.pdf_path == ""
    finally:
        db.close()


def test_review_api_exposes_v3_additive_fields(client):
    tc, tmp_path, _ = client
    pdf_text = "INTERIM ORDER: BBMP and BWSSB shall restore drainage within 4 weeks."
    pdf_path = tmp_path / "v3_fields.pdf"
    _make_sample_pdf(pdf_path, pdf_text)

    extraction = _fake_extraction(
        "WP-V3-2026",
        "within 4 weeks",
        page_text=pdf_text,
        source_quote="BBMP and BWSSB shall restore drainage within 4 weeks",
    )
    extraction["truncated"] = True
    extraction["directives"][0]["responsible_entities"] = ["BBMP", "BWSSB"]
    extraction["directives"][0]["directive_kind"] = "interim"

    plan = {
        **_fallback_plan(),
        "model_used": "gemini-3.6-flash",
        "tokens_in": 111,
        "tokens_out": 77,
    }
    with patch("services.job_service.run_extraction", return_value=extraction), patch(
        "services.action_plan_service.generate_action_plan", return_value=plan
    ):
        res = tc.post(
            "/api/cases/upload",
            files={"file": ("v3_fields.pdf", pdf_path.read_bytes(), "application/pdf")},
        )
    assert res.status_code == 202
    job = tc.get(f"/api/jobs/{res.json()['job_id']}").json()
    assert job["status"] == "completed_with_warnings"
    assert job["truncated"] is True
    assert len(job["pdf_sha256"]) == 64
    assert job["fallback_plans"] == 0
    assert job["repaired_directives"] == 0
    assert "warnings_count" in job

    review = tc.get(f"/api/review/{job['case_id']}").json()
    assert review["truncated"] is True
    directive = review["directives"][0]
    assert directive["directive_kind"] == "interim"
    assert "Bruhat Bengaluru Mahanagara Palike" in directive["responsible_entities"]
    assert directive["deadline_anchor"] is not None
    ap = directive["action_plan"]
    assert ap["model_used"] == "gemini-3.6-flash"
    assert ap["tokens_in"] == 111
    assert ap["tokens_out"] == 77


def test_update_job_retries_transient_operational_error(client):
    from sqlalchemy.exc import OperationalError
    from db.models_sql import IngestionJob
    from services.job_service import _update_job

    tc, _, _ = client
    db = database.SessionLocal()
    try:
        db.add(
            IngestionJob(
                id="job-lock-retry",
                source="upload",
                pdf_path="uploads/lock.pdf",
                pdf_filename="lock.pdf",
                status="queued",
                stage="queued",
                progress_pct=5,
            )
        )
        db.commit()
    finally:
        db.close()

    real_session_local = database.SessionLocal
    calls = {"count": 0}

    class _FlakySession:
        def __init__(self, inner):
            self._inner = inner

        def query(self, *args, **kwargs):
            return self._inner.query(*args, **kwargs)

        def commit(self):
            calls["count"] += 1
            if calls["count"] <= 2:
                raise OperationalError("UPDATE", {}, Exception("database is locked"))
            return self._inner.commit()

        def rollback(self):
            return self._inner.rollback()

        def close(self):
            return self._inner.close()

    sleeps: list[float] = []
    with patch("services.job_service.SessionLocal", side_effect=lambda: _FlakySession(real_session_local())), patch(
        "services.job_service.time.sleep", side_effect=sleeps.append
    ):
        _update_job("job-lock-retry", status="completed", stage="completed", progress_pct=100)

    assert calls["count"] == 3
    assert sleeps == [0.1, 0.25]
    updated = tc.get("/api/jobs/job-lock-retry").json()
    assert updated["status"] == "completed"
    assert updated["stage"] == "completed"
    assert updated["progress_pct"] == 100

    # Exhausting all 3 retries logs cleanly without raising
    always_fail_sleeps: list[float] = []
    with patch(
        "services.job_service.SessionLocal",
        side_effect=lambda: _FlakySession(real_session_local()),
    ), patch("services.job_service.time.sleep", side_effect=always_fail_sleeps.append):
        calls["count"] = -10  # fail every call
        _update_job("job-lock-retry", status="failed")
    assert always_fail_sleeps == [0.1, 0.25, 0.5]
    assert tc.get("/api/jobs/job-lock-retry").json()["status"] == "completed"


def test_targeted_repair_rolls_back_verified_directive_regression(client):
    tc, tmp_path, _ = client

    # 1. Verified directive triggered only by unresolved deadline_raw ("on the next date of hearing");
    #    repair returns an ungrounded quote -> must roll back to the original verified directive.
    pdf_text = "ORDER: The BBMP shall clear stormwater drains on the next date of hearing."
    pdf_path = tmp_path / "repair_rollback.pdf"
    _make_sample_pdf(pdf_path, pdf_text)

    initial_extract = _fake_extraction(
        "WP-ROLLBACK-1",
        "on the next date of hearing",
        page_text=pdf_text,
        source_quote="The BBMP shall clear stormwater drains on the next date of hearing",
    )
    regressing_repair = {
        "repaired": [
            {
                "directive_code": "DIR-1",
                "directive_text": "Clear stormwater drains immediately.",
                "responsible_entities": ["BBMP"],
                "responsible_entity": "BBMP",
                "directive_kind": "operative",
                "deadline_raw": "within 3 days",
                "appeal_flag": False,
                "ambiguity_flag": False,
                "ambiguity_reason": None,
                "source_page": 1,
                "source_quote": "completely hallucinated quote not present in order",
                "confidence": {
                    "directive_text": 0.9,
                    "responsible_entity": 0.9,
                    "deadline": 0.9,
                    "overall": 0.9,
                },
            }
        ],
        "model_used": "gemini-3.6-flash",
        "tokens_in": 120,
        "tokens_out": 40,
    }

    with patch("services.job_service.run_extraction", return_value=initial_extract), patch(
        "services.job_service.run_targeted_repair", return_value=regressing_repair
    ) as repair_mock, patch("services.action_plan_service.generate_action_plan", side_effect=_fallback_plan):
        res = tc.post(
            "/api/cases/upload",
            files={"file": ("repair_rollback.pdf", pdf_path.read_bytes(), "application/pdf")},
        )
    assert res.status_code == 202
    assert repair_mock.call_count == 1
    job = tc.get(f"/api/jobs/{res.json()['job_id']}").json()
    assert job["status"] == "completed"
    assert job["quotes_verified"] == 1
    assert job["quotes_ungrounded"] == 0
    assert job["repaired_directives"] == 0
    assert job["warnings_count"] == 1

    directive = tc.get(f"/api/review/{job['case_id']}").json()["directives"][0]
    assert directive["grounding_status"] == "verified"
    assert directive["source_quote"] == "The BBMP shall clear stormwater drains on the next date of hearing"
    assert directive["deadline_raw"] == "on the next date of hearing"

    # 2. Verified directive missing responsible_entity whose repair preserves verified status
    #    and fills responsible_entity -> accepted and counted as repaired.
    pdf_meta = tmp_path / "repair_meta_ok.pdf"
    _make_sample_pdf(pdf_meta, pdf_text)
    meta_extract = _fake_extraction(
        "WP-META-OK",
        "within 5 days",
        page_text=pdf_text,
        source_quote="The BBMP shall clear stormwater drains on the next date of hearing",
    )
    meta_extract["directives"][0]["responsible_entity"] = None
    meta_extract["directives"][0]["responsible_entities"] = []
    meta_repair = {
        "repaired": [
            {
                "directive_code": "DIR-1",
                "directive_text": "Complete compliance for WP-META-OK immediately.",
                "responsible_entities": ["BBMP"],
                "responsible_entity": "BBMP",
                "directive_kind": "operative",
                "deadline_raw": "within 5 days",
                "appeal_flag": False,
                "ambiguity_flag": False,
                "ambiguity_reason": None,
                "source_page": 1,
                "source_quote": "The BBMP shall clear stormwater drains on the next date of hearing",
                "confidence": {
                    "directive_text": 0.9,
                    "responsible_entity": 0.9,
                    "deadline": 0.9,
                    "overall": 0.9,
                },
            }
        ],
        "model_used": "gemini-3.6-flash",
        "tokens_in": 100,
        "tokens_out": 30,
    }
    with patch("services.job_service.run_extraction", return_value=meta_extract), patch(
        "services.job_service.run_targeted_repair", return_value=meta_repair
    ) as meta_repair_mock, patch("services.action_plan_service.generate_action_plan", side_effect=_fallback_plan):
        res_meta = tc.post(
            "/api/cases/upload",
            files={"file": ("repair_meta_ok.pdf", pdf_meta.read_bytes(), "application/pdf")},
        )
    assert res_meta.status_code == 202
    assert meta_repair_mock.call_count == 1
    meta_job = tc.get(f"/api/jobs/{res_meta.json()['job_id']}").json()
    assert meta_job["status"] == "completed"
    assert meta_job["quotes_verified"] == 1
    assert meta_job["quotes_ungrounded"] == 0
    assert meta_job["repaired_directives"] == 1
    meta_dir = tc.get(f"/api/review/{meta_job['case_id']}").json()["directives"][0]
    assert meta_dir["responsible_entity"] == "Bruhat Bengaluru Mahanagara Palike"


def test_concurrent_extract_and_upload_dedup_queues_single_job(client):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from db.models_sql import IngestionJob

    tc, _, uploads = client
    mock_pdf = get_settings().mock_pdfs_dir / "case3.pdf"
    pdf_bytes = mock_pdf.read_bytes()
    barrier = threading.Barrier(2)

    def _call_extract():
        barrier.wait()
        return tc.post("/api/extract/WA-890-2024")

    def _call_upload():
        barrier.wait()
        return tc.post(
            "/api/cases/upload",
            files={"file": ("case3_race.pdf", pdf_bytes, "application/pdf")},
        )

    # Keep the queued job in-flight so both requests contend strictly on dedup check-then-insert
    with patch("routes.ingestion_routes.execute_ingestion_job"):
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_call_extract)
            f2 = pool.submit(_call_upload)
            r1, r2 = f1.result(), f2.result()

    statuses = sorted([r1.status_code, r2.status_code])
    assert statuses == [200, 202], [(r1.status_code, r1.text), (r2.status_code, r2.text)]
    created = r1.json() if r1.status_code == 202 else r2.json()
    deduped = r1.json() if r1.status_code == 200 else r2.json()
    assert deduped["status"] == "already_queued"
    assert deduped["job_id"] == created["job_id"]

    db = database.SessionLocal()
    try:
        count = db.query(IngestionJob).filter(IngestionJob.pdf_sha256 == created["pdf_sha256"]).count()
        assert count == 1
    finally:
        db.close()

    # If the upload lost the race, its temp file must have been cleaned up
    if r2.status_code == 200:
        assert list(uploads.iterdir()) == []


def test_edit_responsible_entity_and_deadline_sync_on_reload(client):
    tc, tmp_path, _ = client
    pdf_text = "ORDER: BBMP and BWSSB shall restore drains within 4 weeks of receipt of copy."
    pdf_path = tmp_path / "edit_sync.pdf"
    _make_sample_pdf(pdf_path, pdf_text)

    extraction = _fake_extraction(
        "WP-EDIT-SYNC",
        "within 4 weeks of receipt of copy",
        page_text=pdf_text,
        source_quote="BBMP and BWSSB shall restore drains within 4 weeks of receipt of copy",
    )
    extraction["directives"][0]["responsible_entities"] = ["BBMP", "BWSSB"]
    extraction["directives"][0]["responsible_entity"] = "BBMP, BWSSB"

    with patch("services.job_service.run_extraction", return_value=extraction), patch(
        "services.action_plan_service.generate_action_plan", side_effect=_fallback_plan
    ):
        res = tc.post(
            "/api/cases/upload",
            files={"file": ("edit_sync.pdf", pdf_path.read_bytes(), "application/pdf")},
        )
    assert res.status_code == 202
    job = tc.get(f"/api/jobs/{res.json()['job_id']}").json()
    case_id = job["case_id"]
    dir_id = tc.get(f"/api/review/{case_id}").json()["directives"][0]["id"]

    # Confirm initial multi-entity + receipt_of_copy anchor before editing
    before = tc.get(f"/api/review/{case_id}").json()["directives"][0]
    assert len(before["responsible_entities"]) == 2
    assert before["deadline_anchor"] == "receipt_of_copy"

    # Update responsible_entity and deadline to concrete ISO date -> both sync cleanly
    edit_res = tc.patch(
        f"/api/review/{dir_id}/edit",
        json={
            "reviewer_id": "judge_edit",
            "corrected_value": {
                "responsible_entity": "KSPCB",
                "deadline": "2026-08-15",
            },
        },
    )
    assert edit_res.status_code == 200
    reloaded = tc.get(f"/api/review/{case_id}").json()["directives"][0]
    assert reloaded["responsible_entity"] == "KSPCB"
    assert reloaded["responsible_entities"] == ["KSPCB"]
    assert reloaded["deadline"] == "2026-08-15"
    assert reloaded["deadline_anchor"] == "explicit_date"

    # Clear both responsible_entity and deadline -> no stale array or anchor remains
    clear_res = tc.patch(
        f"/api/review/{dir_id}/edit",
        json={
            "reviewer_id": "judge_clear",
            "corrected_value": {
                "responsible_entity": None,
                "deadline": None,
            },
        },
    )
    assert clear_res.status_code == 200
    cleared = tc.get(f"/api/review/{case_id}").json()["directives"][0]
    assert cleared["responsible_entity"] is None
    assert cleared["responsible_entities"] == []
    assert cleared["deadline"] is None
    assert cleared["deadline_anchor"] == "none"


def test_hybrid_upload_passes_vision_pages_and_skips_repair_for_vision_directive(client):
    tc, tmp_path, _ = client
    pdf_path = tmp_path / "hybrid_skip.pdf"
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1_text = (
        "IN THE HIGH COURT OF KARNATAKA AT BENGALURU. WP-HYBRID-1 OF 2026. "
        "Header recitals and appearances on page one exceeding eighty non-whitespace characters."
    )
    p1.insert_textbox(pymupdf.Rect(50, 50, 540, 300), p1_text)
    p2 = doc.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 500, 700), 0)
    pix.set_rect(pix.irect, (180, 180, 180))
    p2.insert_image(pymupdf.Rect(10, 10, 580, 820), stream=pix.tobytes("png"))
    doc.save(str(pdf_path))
    doc.close()

    hybrid_extract = _fake_extraction(
        "WP-HYBRID-1",
        "within 4 weeks",
        page_text=p1_text,
        source_quote="Complete desilting of storm water drains shown on scanned page two",
        claimed_page=2,
    )
    hybrid_extract["page_count"] = 2
    hybrid_extract["pages_text"] = [p1_text, ""]
    hybrid_extract["extraction_mode"] = "hybrid"
    hybrid_extract["vision_pages"] = [2]
    hybrid_extract["assigned_vision_pages"] = [2]

    with patch("services.job_service.run_extraction", return_value=hybrid_extract), patch(
        "services.job_service.run_targeted_repair"
    ) as repair_mock, patch(
        "services.action_plan_service.generate_action_plan", side_effect=_fallback_plan
    ):
        res = tc.post(
            "/api/cases/upload",
            files={"file": ("hybrid_skip.pdf", pdf_path.read_bytes(), "application/pdf")},
        )
    assert res.status_code == 202
    assert repair_mock.call_count == 0
    job = tc.get(f"/api/jobs/{res.json()['job_id']}").json()
    assert job["quotes_ungrounded"] == 0
    assert job["status"] == "completed"
    directive = tc.get(f"/api/review/{job['case_id']}").json()["directives"][0]
    assert directive["grounding_status"] == "skipped"
    assert "vision" in directive["grounding_note"].lower()


def test_upload_dedup_runs_in_threadpool(client):
    from starlette.concurrency import run_in_threadpool as real_run_in_threadpool

    tc, tmp_path, _ = client
    pdf_text = "WP-THREADPOOL: BBMP shall complete compliance immediately."
    pdf_path = tmp_path / "threadpool.pdf"
    _make_sample_pdf(pdf_path, pdf_text)

    dispatched_names: list[str] = []

    async def _spy_run_in_threadpool(func, *args, **kwargs):
        dispatched_names.append(getattr(func, "__name__", repr(func)))
        return await real_run_in_threadpool(func, *args, **kwargs)

    with patch(
        "routes.ingestion_routes.run_in_threadpool",
        side_effect=_spy_run_in_threadpool,
    ), patch(
        "services.job_service.run_extraction",
        return_value=_fake_extraction("WP-THREADPOOL", "within 5 days", page_text=pdf_text),
    ), patch("services.action_plan_service.generate_action_plan", side_effect=_fallback_plan):
        res = tc.post(
            "/api/cases/upload",
            files={"file": ("threadpool.pdf", pdf_path.read_bytes(), "application/pdf")},
        )
    assert res.status_code == 202
    assert "inspect_pdf_pages" in dispatched_names
    assert "_dedup_or_create_upload_job" in dispatched_names
