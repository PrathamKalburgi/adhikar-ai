# Agentic Pipeline v3 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Upgrade AdhikarAI's backend AI pipeline into a reliable, deterministic, self-repairing legal compliance pipeline (Option B) that handles long/hybrid/scanned Indian court judgments, eliminates grounding & normalization false positives, gates appeals before LLM calls, survives restarts, and ships a gold-label evaluation harness.

**Architecture:** Deterministic state machine orchestrating per-page hybrid PDF inspection, tail-first + overlapping chunked extraction (`gemini-helium` with free-tier fallbacks), negation/number-aware cross-page quote grounding, 1 targeted self-repair loop for failures, deterministic Indian legal normalization, appeal-gated rate-limited planning (`gemini-3.5-flash-lite`), and DB-durable job lifecycle with Alembic migration `0003_pipeline_v3`.

**Tech Stack:** Python 3.14, FastAPI, SQLAlchemy 2.1, Alembic, Pydantic v2, `google-genai`, PyMuPDF, SQLite / PostgreSQL, pytest.

**Spec:** `docs/superpowers/specs/2026-12-22-agentic-pipeline-v3-design.md`

## Global Constraints
- No new heavy dependencies (use stdlib `difflib`, `threading`, `hashlib`, `unicodedata`; no Celery/Redis/LangGraph).
- Zero deprecated sampling overrides (`temperature`, `top_p`, `top_k`) or `thinking_budget`; model-aware `thinking_level` clamping preserved.
- Extraction default `gemini-helium` (`MEDIUM`), fallbacks `gemini-4-hydrogen,gemini-3.8-flash,gemini-3.6-flash,gemini-3.5-flash-lite`.
- Action plan default `gemini-3.5-flash-lite` (`MINIMAL`), fallbacks `gemini-3.6-flash` (never escalate plan calls into `gemini-helium`/`gemini-4-hydrogen`).
- Backwards-compatible API responses (additive fields only).
- All tests offline with mocked Gemini calls; real `benchmark_pipeline.py` runs manually with `backend/.env`.

## Review Focus
1. **Negation-flipped or amount-changed quote:** `"shall NOT pay Rs. 500"` vs `"shall pay Rs. 500"` must return `ungrounded`, never `verified` — pinned in Task 3.
2. **Nested historical date inside relative deadline:** `"within 6 weeks from order dated 01.02.2020"` must resolve relative to `01.02.2020` (or `order_date`), never return `2020-02-01` — pinned in Task 4.
3. **Hybrid PDF (digital page-1 stamp + scanned pages 2–5):** page 1 must route as text, pages 2–5 must route as `needs_vision=True` — pinned in Task 2.
4. **Long judgment (>30 pages) with operative order on final page:** Pass A tail-first extraction must read final pages even when total pages exceed `max_pdf_pages` — pinned in Task 2.
5. **Double-clicked upload / restart recovery:** duplicate SHA-256 upload must reuse existing `Case`/`IngestionJob`; orphaned `running` jobs on startup must transition to `failed` — pinned in Task 6.

---

### Task 1: Schema Migration `0003_pipeline_v3` & Config/DB Hardening

**Files:**
- Modify: `backend/core/config.py`
- Modify: `backend/db/database.py`
- Modify: `backend/db/models_sql.py`
- Create: `backend/alembic/versions/0003_pipeline_v3.py`
- Test: `backend/tests/test_api_workflow.py`

**Interfaces:**
- Produces:
  - Config fields: `gemini_plan_fallback_models: str = "gemini-3.6-flash"`, `plan_max_concurrency: int = 2`, `plan_min_interval_seconds: float = 0.5`, `chunk_page_size: int = 25`, `chunk_overlap_pages: int = 3`, `tail_pass_pages: int = 20`, `max_vision_pages: int = 12`, `llm_timeout_seconds: float = 120.0`, `plan_timeout_seconds: float = 60.0`
  - `Case.pdf_sha256`, `Case.truncated`
  - `Directive.responsible_entities` (JSON list), `Directive.directive_kind`, `Directive.deadline_anchor`
  - `ActionPlan.model_used`, `ActionPlan.tokens_in`, `ActionPlan.tokens_out`
  - `IngestionJob.pdf_sha256`, `IngestionJob.fallback_plans`, `IngestionJob.repaired_directives`, `IngestionJob.warnings_count`
  - SQLite `PRAGMA busy_timeout=15000` in `create_db_engine`

- [ ] **Step 1: Add migration roundtrip assertions** checking `0003_pipeline_v3` columns and `busy_timeout` pragma in `test_api_workflow.py` (or a dedicated test).
- [ ] **Step 2: Run pytest to verify failure before changes.**
- [ ] **Step 3: Update `config.py`, `database.py`, `models_sql.py`, and create `0003_pipeline_v3.py`** with full reversible `upgrade()` / `downgrade()` using `batch_alter_table` for SQLite compatibility.
- [ ] **Step 4: Run `alembic upgrade head && downgrade base && upgrade head` and pytest on Task 1 test.**

---

### Task 2: Per-Page Hybrid PDF Inspection, Schema Hygiene, Tail-First Chunking & Injection Defense

**Files:**
- Modify: `backend/services/extraction_service.py`
- Test: `backend/tests/test_extraction_v3.py`

**Interfaces:**
- Produces:
  - `PagePayload(page_number: int, text: str, non_whitespace: int, image_area_ratio: float, needs_vision: bool)`
  - `PdfInspectionPayload` updated with `pages: list[PagePayload]`, `vision_pages: list[int]`, `extraction_strategy: Literal["text", "vision", "hybrid"]`
  - `strip_json_schema_defaults(schema: dict) -> dict` (strips `"default"` keys recursively so Gemini strict JSON schema works cleanly)
  - `ExtractionResultSchema` with required `directives: list[ExtractedDirectiveSchema]`, `directive_kind` enum, `responsible_entities: list[str]`, no `deadline_resolved`
  - `extract_text_segments(payload) -> tuple[str, list[int]]` (operative tail-first + overlapping chunks)
  - `run_extraction(pdf_path, inspection=None) -> dict[str, Any]` with XML delimiters, anti-injection instructions, `http_options` timeout, `with genai.Client(...) as client:`, tokens captured *before* JSON parsing, permanent-error fast-fail (`400`/`401`/`403`/`ValidationError`), `finish_reason` inspection, and `run_targeted_repair(...) -> dict[str, Any]`

- [ ] **Step 1: Write failing tests** in `backend/tests/test_extraction_v3.py` covering:
  - Hybrid PDF detection (digital page-1 stamp + image-dominant page-2 → page-1 text, page-2 `needs_vision=True`)
  - Unicode NFKC ligature + de-hyphenation (`"compli-\nance"` → `"compliance"`, `"ﬁling"` → `"filing"`)
  - `strip_json_schema_defaults` removes `"default"` keys and preserves `required: ["directives"]` (`{}` rejected by `ExtractionResultSchema.model_validate_json`)
  - Permanent errors (`401`, `403`, `400`) fail fast without cycling fallback chain; `404` on final model does not retry 3×
  - `build_extraction_batches` puts final operative pages in Pass A even for 140-page mock payload
  - Token usage preserved even when JSON parsing fails (returns tokens in error metadata or partial dict)
- [ ] **Step 2: Run pytest to verify failures.**
- [ ] **Step 3: Implement Task 2 changes in `extraction_service.py`.**
- [ ] **Step 4: Run `pytest tests/test_extraction_v3.py -v` and confirm all pass.**

---

### Task 3: Negation-, Number- & Cross-Page-Aware Grounding Verifier

**Files:**
- Modify: `backend/services/grounding_service.py`
- Modify: `backend/tests/test_grounding.py`

**Interfaces:**
- Produces:
  - `ground_directives_against_pdf(directives, pages_text, extraction_mode="text") -> GroundingStats`
  - Preserves polarity tokens (`not`, `no`, `nor`, `never`, `without`, `unless`, `stayed`, `dismissed`, `withdrawn`, `rejected`), numbers/amounts/dates, and short legal acronyms (`dc`, `cp`, `hc`, `sc`, `oa`, `wp`, `rs`, `ia`)
  - Strips filler stopwords (`the`, `and`, `for`, `with`, `that`, `this`, `from`, `shall`, `court`, `order`, `dated`, `under`, `herein`)
  - Checks **full normalized quote** (with sliding window + `difflib.SequenceMatcher` alignment across page `N` and `[N-1, N, N+1]`), prefers **last** matching page on relocation, rejects polarity flip or missing critical numbers, and never falls back to paraphrased `directive_text` for `verified`.

- [ ] **Step 1: Add failing tests** in `test_grounding.py` for:
  - Negation flip (`shall NOT submit ... within eight weeks` vs `shall submit ... within four weeks`) → `ungrounded`
  - Amount/number conflict (`Rs. 500` on `12/06/2025` vs `Rs. 5000` on `12/06/2025`) → `ungrounded`
  - Hyphenation/ligature normalization (`compli-\nance`, `ﬁle`) → `verified`
  - Cross-page directive spanning pages 3–4 → `verified`
  - Duplicate quote on page 4 and page 74 → relocates to operative page **74** (last match)
  - Missing `source_quote` → `ungrounded` (never silently `verified`)
  - First 12 words verbatim + hallucinated tail deadline → `ungrounded`
- [ ] **Step 2: Run pytest to verify failures.**
- [ ] **Step 3: Implement hardened `grounding_service.py`.**
- [ ] **Step 4: Run `pytest tests/test_grounding.py -v` and confirm all pass.**

---

### Task 4: Indian Legal Normalization v3 (Dates, Multi-Entity, Validator)

**Files:**
- Modify: `backend/normalization/date_standardizer.py`
- Modify: `backend/normalization/entity_resolution.py`
- Modify: `backend/normalization/validator.py`
- Modify: `backend/services/normalization_service.py`
- Modify: `backend/tests/test_normalization.py`

**Interfaces:**
- Produces:
  - `DeadlineResolution(resolved_date: Optional[str], anchor_type: str, is_ambiguous: bool, note: Optional[str])`
  - `resolve_deadline(raw_deadline, reference_date=None) -> DeadlineResolution` (plus `standardize_deadline(...) -> Optional[str]` wrapper)
  - `resolve_entities(raw_entity) -> tuple[list[str], bool]` (plus `resolve_entity(...) -> tuple[Optional[str], bool]` wrapper)
  - `normalization_service.normalize_extraction(...)` populates `responsible_entities`, `deadline_anchor`, `directive_kind`, flags unparsed non-empty `deadline_raw`, and stops silently clamping `source_page > page_count` before grounding.

- [ ] **Step 1: Add failing tests** in `test_normalization.py` for:
  - `"within a period of eight weeks"`, `"two months' time"`, `"within 4 (four) weeks"`, `"within three (3) months"`, `"not later than 6 weeks"`, `"within twenty-one days"`
  - `"within 6 weeks from the date of order dated 01.02.2020"` → `2020-03-14` (NOT `2020-02-01`)
  - `"10.05.2024 to 30.06.2024"` → `2024-06-30` (end date)
  - `"8 weeks from receipt of certified copy"` → `anchor_type="receipt_of_copy"`, `is_ambiguous=True`
  - `"prior to the next listing"` → `resolved_date=None`, `anchor_type="next_hearing"`, `is_ambiguous=True`
  - `"Ministry of Environment, Forest and Climate Change and CPCB"` → BOTH resolved, `ambiguity=False`
  - `"State of Maharashtra, PWD and BMC"` → preserves all entities (flags unknown parts instead of dropping silently)
  - Validator flags `source_page is None`, missing `source_quote`, unparsed `deadline_raw`, and duplicate directive texts.
- [ ] **Step 2: Run pytest to verify failures.**
- [ ] **Step 3: Implement Task 4 upgrades.**
- [ ] **Step 4: Run `pytest tests/test_normalization.py -v` and confirm all pass.**

---

### Task 5: Appeal-Gated, Rate-Limited Action Planning & Telemetry

**Files:**
- Modify: `backend/services/action_plan_service.py`
- Modify: `backend/services/db_service.py`
- Test: `backend/tests/test_action_plan_v3.py`

**Interfaces:**
- Produces:
  - Appeal-gated deterministic frozen plan (`generation_source="frozen_rule"`, 0 tokens, zero LLM calls when `appeal_flag=True`)
  - Rate-limited execution (`PLAN_MAX_CONCURRENCY`, `PLAN_MIN_INTERVAL_SECONDS`), plan fallback chain capped to `gemini_plan_fallback_models` (never `gemini-helium`/`gemini-4-hydrogen`), `with genai.Client(...) as client:` per call or thread-safe closed context
  - Strict `timeline_days`: `None` when deterministic timeline is `None` (never accepts LLM-invented integer); computed from `date.today()` (remaining days, `0` when overdue)
  - `ActionPlan` persisted with `model_used`, `tokens_in`, `tokens_out`, linked by `directive_code`
  - XML-delimited untrusted fields in planning prompt

- [ ] **Step 1: Write failing tests** in `test_action_plan_v3.py` for:
  - `appeal_flag=True` makes zero Gemini client calls and outputs frozen steps + `generation_source="frozen_rule"`
  - LLM-invented `timeline_days=45` when `default_timeline=None` is discarded → `None`
  - Plan fallback chain excludes `gemini-helium` and `gemini-4-hydrogen`
  - Overdue historical deadline computes `timeline_days=0` (not span from `order_date`)
- [ ] **Step 2: Run pytest to verify failures.**
- [ ] **Step 3: Implement Task 5 changes in `action_plan_service.py` and `db_service.py`.**
- [ ] **Step 4: Run `pytest tests/test_action_plan_v3.py -v` and confirm all pass.**

---

### Task 6: Durable Job Lifecycle, Targeted Repair Pass, Dedup & Startup Recovery

**Files:**
- Modify: `backend/services/job_service.py`
- Modify: `backend/routes/ingestion_routes.py`
- Modify: `backend/routes/review_routes.py`
- Modify: `backend/main.py`
- Modify: `backend/tests/test_api_workflow.py`

**Interfaces:**
- Produces:
  - `recover_orphaned_jobs()` invoked inside `main.py` lifespan
  - `_update_job` retries transient `OperationalError` (3× backoff) instead of swallowing silently
  - Targeted self-repair stage (`repairing`, 78%) triggered max 1× for `ungrounded` quotes, missing entity/deadline, or suspiciously empty `directives == []`
  - Final job statuses: `completed` | `completed_with_warnings` | `failed`
  - SHA-256 PDF dedup + in-flight `IngestionJob` dedup on both `/api/extract/{case_id}` and `/api/cases/upload`
  - `run_in_threadpool(inspect_pdf_pages, ...)` in async upload handler
  - `IntegrityError` retry loop in `_unique_case_number`
  - Real `model_used` recorded on failure; `pdf_path` cleared when temp file is unlinked

- [ ] **Step 1: Add failing tests** in `test_api_workflow.py` for:
  - Startup `recover_orphaned_jobs()` marks stale `running`/`queued` jobs as `failed`
  - Duplicate SHA-256 upload reuses existing `Case` (returns `200`, `already_exists`)
  - In-flight `IngestionJob` dedup prevents duplicate queued jobs
  - Targeted repair pass fixes an initially ungrounded quote in 1 retry and records `repaired_directives=1`
  - Still-ungrounded directive yields `status="completed_with_warnings"` and `warnings_count=1`
- [ ] **Step 2: Run pytest to verify failures.**
- [ ] **Step 3: Implement Task 6 changes across `job_service.py`, `ingestion_routes.py`, `review_routes.py`, `main.py`.**
- [ ] **Step 4: Run full `pytest -v` and confirm all tests pass.**

---

### Task 7: Gold-Label Eval Harness & Additive Frontend Compatibility

**Files:**
- Create: `backend/evals/gold_cases.json`
- Modify: `backend/scripts/benchmark_pipeline.py`
- Modify: `frontend/lib/types.ts`
- Modify: `frontend/app/page.tsx` (handle `completed_with_warnings` + show `repaired` / `fallback_plans`)
- Modify: `frontend/app/review/[id]/page.tsx` (show `responsible_entities` when >1 + `deadline_anchor` note + `truncated` notice)

- [ ] **Step 1: Seed `backend/evals/gold_cases.json`** with verified baseline labels for `case1.pdf` (`COM.A.P.No.139/2024`, 1 registry directive, no deadline) and `case4.pdf` (`W.P.No.14690/2017`, 0 directives negative case), plus schema for adding `case2.pdf` and `case3.pdf`.
- [ ] **Step 2: Upgrade `benchmark_pipeline.py`** with `--eval` mode computing directive recall/precision/F1, deadline exact match, negative-case false positives, per-PDF fault isolation, and printing `Model`, `Trunc`, `Rep`, `FB` columns.
- [ ] **Step 3: Update additive TypeScript types & minimal UI badges** for `completed_with_warnings`, `repaired_directives`, `fallback_plans`, `responsible_entities`, and `deadline_anchor`.
- [ ] **Step 4: Run full verification:** `pytest -v`, `alembic upgrade head && downgrade base && upgrade head`, `npm run typecheck`, `npm run build`, and live `benchmark_pipeline.py --cases case1.pdf case4.pdf --eval`.
