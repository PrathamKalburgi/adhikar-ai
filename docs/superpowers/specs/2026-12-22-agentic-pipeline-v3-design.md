# AdhikarAI — Deterministic Agentic Pipeline v3 Design

**Date:** 2026-12-22  
**Branch:** `feat/overhaul`  
**Status:** Proposed (approved direction: Option B from AI workflow audit)

## Intent & Why

AdhikarAI's v2 pipeline (`gemini-helium` extraction → regex normalization → bag-of-words grounding → parallel `gemini-3.5-flash-lite` planning) works on short digital orders (`case1.pdf`, `case4.pdf`) but failed an independent audit against real Indian High Court / Supreme Court judgments. Front-truncation drops operative orders on long PDFs, grounding marks inverted-meaning (`NOT`) text as `verified`, hybrid scanned PDFs skip vision, nested dates and common Indian judicial deadline phrasings fail silently, multi-respondent directives drop authorities, `appeal_flag=True` directives still burn LLM calls, and `BackgroundTasks` loses in-flight jobs on restart.

Pipeline v3 upgrades this into a **deterministic state machine with targeted LLM passes** — real per-page inspection, tail-first + overlapping chunked extraction, strict negation/number-aware grounding, a single targeted self-repair pass, appeal-gated rate-limited planning, durable DB-backed job recovery, and a real gold-label evaluation harness — without heavy multi-agent framework bloat or external brokers.

## Goals, Non-Goals & Anti-Goals

**Goals**
- Never silently drop operative `ORDER`/`DIRECTIONS` sections on long judgments (76–250+ pages).
- Handle born-digital, scanned, and **hybrid** PDFs (digital cover/footer + scanned body pages).
- Eliminate grounding false positives on negations (`not`/`no`/`stay`/`without`), numbers, currency, dates, and case citations; handle line-wrap hyphens, ligatures (`ﬁ`/`ﬂ`), and cross-page quotes.
- Correctly parse Indian judicial deadlines and preserve **multiple** responsible entities per directive with jurisdiction intact.
- Gate `appeal_flag=True` directives deterministically (zero wasted LLM tokens, no active steps beside frozen notice).
- Prevent free-tier `429` storms, schema `{}` vacuous passes, permanent-error retry loops (`400`/`401`/`403`), unclosed HTTP clients, and prompt injection.
- Persist job state durably with startup orphan recovery, SQLite `busy_timeout`, SHA-256 upload deduplication, and in-flight job deduplication.
- Ship a gold-label evaluation harness measuring directive recall/precision/F1, deadline exact match, entity recall, negation accuracy, and grounding precision.

**Non-Goals**
- Adding Celery/Redis/Temporal or external multi-agent orchestration frameworks (LangGraph/CrewAI).
- Authentication/RBAC or multi-tenant user accounts (separate future spec).
- Replacing SQLAlchemy/Alembic or changing the dark frontend design system.

**Anti-Goals**
- Multi-agent "debate" swarms that triple free-tier quota usage with no measured recall gain.
- Marking an unverified or repaired-but-still-failing directive silently as `verified`.
- Escalating rate-limited action-plan calls into flagship `gemini-helium` extraction quota.

## Constraints

- Python `3.14`, FastAPI, SQLAlchemy `2.1`, Alembic, Pydantic v2, `google-genai>=1.0.0`, `pymupdf>=1.24.9`, SQLite (dev/test) + PostgreSQL (prod).
- Default free-tier model routing: extraction `gemini-helium` (`MEDIUM`), fallbacks `gemini-4-hydrogen,gemini-3.8-flash,gemini-3.6-flash,gemini-3.5-flash-lite`; planning `gemini-3.5-flash-lite` (`MINIMAL`), plan fallbacks `gemini-3.6-flash` (never escalating to `gemini-helium`/`gemini-4-hydrogen`).
- No deprecated sampling parameters (`temperature`, `top_p`, `top_k`) or `thinking_budget`; model-aware `thinking_level` clamping preserved.
- Preserve existing API routes and frontend compatibility (additive fields only; no breaking changes to `/api/review/{id}` or `/api/dashboard`).

## Approaches Considered

1. **Option A — Surgical Hardening:** Fix grounding, date/entity regex, schema stripping, appeal gating, and `busy_timeout` in place. Rejected because single-pass front-truncated extraction still drops operative orders and hybrid PDFs still fail.
2. **Option B — Deterministic Agentic Pipeline v3 (Selected):** Option A plus per-page hybrid routing, two-pass tail-first + overlapping chunk extraction with directive role classification, 1 targeted self-repair pass for failures, global RPM semaphore, SHA-256/in-flight dedup, durable orphan recovery, and gold-label eval harness.
3. **Option C — Full Multi-Agent Framework (LangGraph + Celery/Redis):** Rejected as premature operational complexity before baseline gold evals exist.

## Design Decisions

1. **Per-page hybrid PDF inspection (`pdf_inspection.py` / `extraction_service.py`)**
   - Compute text normalized with Unicode NFKC + de-hyphenation (`word-\nword` → `wordword`) per page using block-sorted `get_text("blocks", sort=True)`.
   - Classify each page individually: `needs_vision = (non_whitespace_chars < 80) or (image_area_ratio > 0.6 and non_whitespace_chars < 250)`.
   - Digital pages send text; scanned pages (or scanned-only PDFs) render bounded PNG/PDF slices with `Part.from_bytes` (respecting `max_vision_pages`, avoiding buffering >25 MB whole files blindly).

2. **Two-pass tail-first + chunked extraction (`extraction_service.py`)**
   - Untrusted document text is wrapped inside `<judgment_text>...</judgment_text>` with explicit prompt-injection defense instructions.
   - Strip JSON Schema `"default"` keys recursively and enforce `required` on `directives` (and `compliance_steps` with `minItems=3, maxItems=3`); remove `deadline_resolved` from extraction schema.
   - Short judgments (`<= 30` pages and `<= 120_000` chars): single structured pass classifying each directive as `directive_kind: operative | interim | historical_quoted | prayer` (filtering out `historical_quoted` and `prayer` unless expressly re-affirmed).
   - Long judgments (`> 30` pages or `> 120_000` chars):
     - **Pass A (Tail-first):** locate operative headings (`ORDER`, `DIRECTIONS`, `CONCLUSIONS`, `OPERATIVE PORTION`, `DISPOSED OF`) in the final 40% or take the last 20 pages.
     - **Pass B (Sliding window):** scan remaining earlier pages in 25-page chunks with 3-page overlap strictly for binding *operative/interim* directions directed at a government/public/registry body.
     - Deduplicate merged directives by normalized text + quote similarity and keep the later/operative occurrence.
   - `extract_usage_tokens(response)` runs *before* JSON schema validation so billed tokens on malformed HTTP 200 responses are always accounted for.
   - Permanent errors (`400`/`401`/`403`/`ValidationError`) fail fast without cycling across all 5 fallback models; `404` moves directly to next model without retrying the last model 3×; HTTP timeout (`120s` extraction, `60s` planning) + `with genai.Client(...) as client:`.

3. **Strict grounding & targeted self-repair (`grounding_service.py`, `job_service.py`)**
   - Grounding normalizes NFKC, de-hyphenates line wraps, builds `[N-1, N, N+1]` cross-page windows, **keeps all legal negations (`not`, `no`, `nor`, `never`, `without`, `unless`, `stayed`, `dismissed`), numbers, currency, dates, and short acronyms (`dc`, `cp`, `hc`, `sc`, `oa`, `wp`, `rs`)**, strips high-frequency filler stopwords (`the`, `of`, `in`, `to`, `and`, `shall`, `court`, `order`, `dated`, `under`), and checks **full quote alignment** (not just first 12 words!).
   - Rejects match if polarity flips (quote claims positive obligation while matched span contains negation token absent from quote, or vice versa) or key numbers/dates conflict.
   - Relocation prefers the **last** matching page (operative order over earlier recital).
   - Never silently falls back to paraphrased `directive_text` for `verified` status; missing `source_quote` yields `ungrounded`.
   - **Targeted repair loop (max 1 retry):** run only for directives with `grounding_status == "ungrounded"`, or `responsible_entity is None`, or `deadline_raw` unparsed, or `directives == []` when judgment tail does not match a pure dismissal/withdrawal pattern. Pass only the failing item + ±2 source pages (or tail 5 pages for empty results) asking Gemini for exact verbatim quote/correction or confirmation that no enforceable directive exists. Still-failing items persist with `grounding_status="ungrounded"`, `ambiguity_flag=True`, and job finishes as `completed_with_warnings`.

4. **Deterministic Indian legal normalization (`date_standardizer.py`, `entity_resolution.py`, `validator.py`)**
   - `date_standardizer.py`: parse relative durations *before* embedded literal dates (fixing `"within 6 weeks from order dated 01.02.2020"`). Support `"within a period of X weeks"`, `"two months' time"`, `"within 4 (four) weeks"`, `"within three (3) months"`, `"not later than X weeks"`, compound number words (`twenty-one`..`ninety-nine`), `"10.05.2024 to 30.06.2024"` (take end date). Return structured `DeadlineResolution(resolved_date, anchor_type, is_ambiguous, note)` distinguishing `order_date`, `receipt_of_copy`, `next_hearing`, `event_triggered`, `explicit_date`, `urgent_unspecified`. Flag unparseable non-empty `deadline_raw` in `ambiguity_flag`/`ambiguity_reason`.
   - `entity_resolution.py`: add `resolve_entities(raw) -> tuple[list[str], bool]` supporting multi-respondent strings split on `;`, `,`, ` and `, `&` (careful not to split canonical names containing `"and"` / `"&"` like `"Ministry of Environment, Forest and Climate Change"` or `"Health & Family Welfare"`!), matching full canonical names **before** short acronyms, preserving jurisdiction qualifiers (`"District Collector, Vellore"`), and flagging unresolved entities. Keep `resolve_entity(raw)` backwards-compatible.
   - `normalization_service.py`: never silently clamp `source_page > page_count` before grounding; preserve claimed page for grounding/validation error reporting and only nullify if outside bounds post-grounding.
   - `validator.py`: flag `source_page is None`, missing/short `source_quote`, unparsed non-empty `deadline_raw`, and duplicate directive text.

5. **Appeal-gated, rate-limited planning (`action_plan_service.py`)**
   - If `appeal_flag=True`, skip LLM completely and emit deterministic frozen plan (`action="No action — directive frozen pending appeal."`, `compliance_steps=["Confirm active stay/appeal docket status", "Monitor next hearing date", "Do not execute directive until stay is vacated"]`, `generation_source="frozen_rule"`, 0 tokens).
   - Wrap remaining plan calls in a module-level semaphore + minimum interval rate limiter (`PLAN_MAX_CONCURRENCY=2`, `PLAN_MIN_INTERVAL_SECONDS=0.5`, configurable). Never escalate plan retries into `gemini-helium` or `gemini-4-hydrogen`.
   - Wrap untrusted directive fields in XML delimiters inside the planning prompt.
   - Stop accepting LLM-invented `timeline_days` when deterministic timeline is `None`. Compute `timeline_days` consistently from `date.today()` (remaining days, `0` if overdue, `None` if no deadline).
   - Persist `model_used`, `tokens_in`, `tokens_out` on `ActionPlan`, and `fallback_plans` + `warnings_count` + `repaired_directives` on `IngestionJob`; persist `truncated` + `pdf_sha256` on `Case`; persist `responsible_entities` (JSON list) + `directive_kind` + `deadline_anchor` on `Directive` (Alembic migration `0003_pipeline_v3`).

6. **Durable DB job state, dedup & startup recovery (`database.py`, `job_service.py`, `ingestion_routes.py`, `main.py`)**
   - Add `PRAGMA busy_timeout=15000` on SQLite connections.
   - Retry transient DB lock errors inside `_update_job` (3× with short backoff) instead of silently swallowing them.
   - On FastAPI startup (`lifespan`), mark any orphaned `queued`/`running` jobs left by a prior crash/restart as `failed` (`"Interrupted by server restart"`).
   - Deduplicate in-flight `IngestionJob`s for the same `source_ref` or `pdf_sha256` (return `200` with existing `job_id`), and return existing `Case` on matching `pdf_sha256` upload (unless `?force=true`).
   - Run `inspect_pdf_pages()` via `starlette.concurrency.run_in_threadpool` in `async def upload_and_process_pdf`.
   - Catch `IntegrityError` on `_unique_case_number` race and retry suffixing inside save.
   - Record real `model_used` on failure; keep `pdf_path` honest (set `None` when temp PDF is cleaned up on failure).

7. **Gold-label eval harness (`backend/evals/`, `scripts/benchmark_pipeline.py`)**
   - Add a small curated gold dataset schema (`backend/evals/gold_cases.json`) plus a scoring script supporting directive recall/precision/F1 (fuzzy match), deadline exact match, entity recall, negation preservation, and `0`-directive negative-case false-positive rate.
   - Fix `benchmark_pipeline.py` to print `model_used`, `truncated`, `fallback_plans`, `repaired`, and isolate per-PDF exceptions so one bad PDF doesn't abort the batch.

## Left to Builder
- Exact wording of XML anti-injection delimiters and system prompt examples.
- Choice of fuzzy matcher (`difflib.SequenceMatcher` stdlib — no new dependency required).
- Minor frontend display polish for additive fields (`completed_with_warnings` status badge, `responsible_entities` display when >1, `deadline_anchor` note, `truncated` warning banner in Review Portal).
