# AdhikarAI

> From Court Judgments to Human-Verified Government Action Plans

AdhikarAI transforms unstructured Indian court judgment PDFs into structured, human-verified compliance action plans. Every extracted directive passes through deterministic normalization, AI action plan generation, and a strict Human-in-the-Loop (HITL) review gate before appearing on the Trusted Compliance Dashboard or triggering deadline alerts.

## Architecture

```text
PDF Upload / Mock High Court CIS
        ↓
PyMuPDF Extraction + Gemini Structured Output (google-genai)
        ↓
Deterministic Normalization (word-boundary entity map, order-date anchoring, strict validation)
        ↓
Action Plan Generation (runs outside DB transactions, appeal-aware, deterministic fallback)
        ↓
HITL Review Portal (real PDF.js viewer + quote highlight, edit/approve/reject/reset, audit logs)
        ↓
Trusted Dashboard (strictly human-verified directives, true deadline urgency)
        ↓
Deadline Alerts (UTC deduplicated, excludes appealed/frozen & complied directives)
```

## Key Improvements in v2.0

- **Non-destructive multi-case storage** with `/cases` library, duplicate-safe mock CIS imports, and cascading delete (uploaded PDFs cleaned up while `mock_pdfs/` stay intact).
- **Real PDF viewer** powered by `pdfjs-dist` streaming `/api/cases/{id}/pdf` with zoom, pagination, fullscreen mode, auto-jump to `source_page`, and text-layer quote highlighting.
- **Strict HITL trust boundary**: unverified and rejected directives never appear on `/api/dashboard`, compliance status updates on unverified directives return `409 Conflict`, and resets persist to the database with full `ReviewLog` audit history.
- **Urgency vs AI confidence separated**: dashboard KPIs and urgency filters compute real calendar deadline urgency (`overdue`, `critical`, `upcoming`, `on_track`, `frozen`, `none`), independent of AI confidence scores.
- **Hardened ingestion & security**: case-insensitive `.pdf` check, `%PDF-` magic-byte check, streaming max-size guard (`413`), UUID server filenames, path-confinement checks on PDF serving, explicit CORS origins, and typed `pydantic-settings` config.
- **AI Pipeline v2 (free-tier hybrid Gemini chain)**: uses **`gemini-helium`** (`MEDIUM` thinking) as primary legal extraction model, automatically falling back across **`gemini-4-hydrogen` → `gemini-3.8-flash` → `gemini-3.6-flash` → `gemini-3.5-flash-lite`** on `429`/`404`/`503` errors, and runs parallel action-plan generation on **`gemini-3.5-flash-lite`** (`MINIMAL` thinking) to conserve quota. Model-aware `thinking_level` clamping prevents invalid-argument errors across tiers, with zero deprecated sampling overrides (`temperature`/`top_p`/`top_k`).
- **Async job queue & live stage tracker**: persistent `ingestion_jobs` table (`0002_ingestion_jobs_grounding` migration) exposes `202 Accepted` ingestion with live 8-stage polling (`queued → reading_pdf → extracting → normalizing → verifying_quotes → planning → saving → completed`), token accounting, latency, and automatic scanned-PDF multimodal vision fallback.
- **Deterministic quote & page grounding**: verifies every extracted `source_quote` against real PyMuPDF per-page text, auto-correcting drifted `source_page` numbers (`relocated`) and flagging ungrounded claims (`ungrounded`) before human review.
- **Modern Gemini SDK & clean transactions**: uses `google-genai` with `response_json_schema`, lazy client init, and parallel LLM planning executed outside DB transactions.
- **Deterministic normalization fixes**: word-boundary longest-first entity matching (eliminates substring false positives like `"dc"` in `"education"`), order-date-anchored relative deadlines via `relativedelta`, Indian date formats (`DD.MM.YYYY`, `31st March 2025`), and strict calendar/type validation (rejects booleans, `NaN`, and invalid dates like `2024-02-31`).
- **PostgreSQL + SQLite parity**: initial Alembic migration (`0001_initial_schema`), `docker-compose.yml` for Postgres 16 + backend + frontend, and instant zero-config SQLite fallback for local development and tests.

## Quick Start (Docker Compose — PostgreSQL)

```bash
docker compose up --build
```

- Frontend: `http://localhost:3000`
- Backend API: `http://127.0.0.1:8001`
- API Docs: `http://127.0.0.1:8001/docs`

## Local Development (SQLite Fallback or PostgreSQL)

### Backend

```bash
cd backend
python -m venv .venv

# Windows (PowerShell)
.venv\Scripts\Activate.ps1
# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env   # Add GEMINI_API_KEY (and optional DATABASE_URL / RESEND_API_KEY)
alembic upgrade head
uvicorn main:app --reload --port 8001
```

### Frontend

```bash
cd frontend
npm install
cp .env.example .env.local
npm run dev
```

## API Reference

| Method | Route | Description |
|---|---|---|
| `GET` | `/api/health` | Database & configuration readiness check |
| `GET` | `/api/mock-cis/cases` | List preloaded mock CIS judgments with import status |
| `POST` | `/api/extract/{case_id}` | Extract a mock CIS judgment (idempotent unless `?force=true`) |
| `POST` | `/api/cases/upload` | Validate, store, and extract an uploaded judgment PDF |
| `GET` | `/api/jobs` | List recent async ingestion pipeline jobs |
| `GET` | `/api/jobs/{job_id}` | Poll live stage progress, grounding counts, and token usage |
| `GET` | `/api/cases` | List all ingested cases with review counts |
| `GET` | `/api/cases/{case_id}` | Case metadata and directive counts |
| `GET` | `/api/cases/{case_id}/pdf` | Stream the real PDF binary safely |
| `DELETE` | `/api/cases/{case_id}` | Delete a case, its records, and uploaded PDF |
| `GET` | `/api/review/{case_id}` | Case metadata, directives, confidence, action plans, and logs |
| `PATCH` | `/api/review/{directive_id}/approve` | Approve & promote directive to Trusted Dashboard |
| `PATCH` | `/api/review/{directive_id}/edit` | Edit, validate, log diff, and approve directive |
| `PATCH` | `/api/review/{directive_id}/reject` | Reject directive with mandatory audit reason |
| `PATCH` | `/api/review/{directive_id}/reset` | Persistently reset directive to pending review |
| `GET` | `/api/review/directive/{directive_id}/logs` | Immutable audit history for a directive |
| `GET` | `/api/dashboard` | Verified-only directives with urgency KPIs and filters |
| `PATCH` | `/api/dashboard/{directive_id}/status` | Update compliance status (`verified`/`in_progress`/`complied`/`overdue`) |
| `POST` | `/api/alerts/run` | Trigger UTC-deduplicated alert check (excludes appealed directives) |
| `GET` | `/api/alerts` | Recent sent/simulated/failed alert log |

## Testing & Verification

```bash
# Backend unit & end-to-end API tests (runs real Alembic 0001+0002 migrations on isolated SQLite)
cd backend
pytest -v

# Benchmark real extraction + grounding + planning on mock_pdfs (requires GEMINI_API_KEY in backend/.env)
python scripts/benchmark_pipeline.py
python scripts/benchmark_pipeline.py --cases case1.pdf case4.pdf --model gemini-4-hydrogen --extraction-thinking low

# Frontend typecheck & production build
cd frontend
npm run typecheck
npm run build
```

## License

Built for the AI for Bharat Hackathon 2026 and actively overhauled for production reliability.
