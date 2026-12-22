"""Benchmark AdhikarAI AI Pipeline v2 on real mock court judgments.

Usage (from backend/):
    .venv\\Scripts\\python.exe scripts\\benchmark_pipeline.py
    .venv\\Scripts\\python.exe scripts\\benchmark_pipeline.py --cases case1.pdf case4.pdf
    .venv\\Scripts\\python.exe scripts\\benchmark_pipeline.py --extraction-thinking medium --plan-thinking low
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from core.config import get_settings, reset_settings_cache  # noqa: E402
from services.action_plan_service import generate_action_plans_for_case  # noqa: E402
from services.extraction_service import inspect_pdf, run_extraction  # noqa: E402
from services.grounding_service import ground_directives_against_pdf  # noqa: E402
from services.normalization_service import normalize_extraction  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark AdhikarAI pipeline on mock_pdfs.")
    parser.add_argument(
        "--cases",
        nargs="*",
        default=None,
        help="Optional list of filenames under mock_pdfs (defaults to all PDFs).",
    )
    parser.add_argument("--model", default=None, help="Override GEMINI_MODEL.")
    parser.add_argument(
        "--extraction-thinking",
        default=None,
        help="Override GEMINI_EXTRACTION_THINKING_LEVEL (MINIMAL|LOW|MEDIUM|HIGH).",
    )
    parser.add_argument(
        "--plan-thinking",
        default=None,
        help="Override GEMINI_PLAN_THINKING_LEVEL (MINIMAL|LOW|MEDIUM|HIGH).",
    )
    args = parser.parse_args()

    if args.model:
        os.environ["GEMINI_MODEL"] = args.model
    if args.extraction_thinking:
        os.environ["GEMINI_EXTRACTION_THINKING_LEVEL"] = args.extraction_thinking
    if args.plan_thinking:
        os.environ["GEMINI_PLAN_THINKING_LEVEL"] = args.plan_thinking
    reset_settings_cache()

    settings = get_settings()
    if not settings.gemini_api_key:
        print("ERROR: GEMINI_API_KEY is not set. Add it to backend/.env and retry.", file=sys.stderr)
        return 1

    pdf_dir = settings.mock_pdfs_dir
    if args.cases:
        targets = [pdf_dir / name for name in args.cases]
    else:
        targets = sorted(pdf_dir.glob("*.pdf"))

    if not targets:
        print(f"No PDFs found in {pdf_dir}", file=sys.stderr)
        return 1

    print(
        f"Benchmarking extraction={settings.gemini_model} "
        f"(thinking={settings.gemini_extraction_thinking_level}, "
        f"fallbacks={settings.gemini_fallback_models_list}), "
        f"plan={settings.gemini_plan_model} "
        f"(thinking={settings.gemini_plan_thinking_level}, "
        f"max_workers={settings.action_plan_max_workers})"
    )
    print("-" * 108)
    print(
        f"{'PDF':<12} {'Pages':>5} {'Mode':<10} {'Dirs':>4} "
        f"{'Ver':>3} {'Rel':>3} {'Ung':>3} {'Amb':>3} {'LLM':>3} "
        f"{'TokIn':>7} {'TokOut':>6} {'Time(s)':>8}"
    )
    print("-" * 108)

    report: dict = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "model": settings.gemini_model,
        "extraction_thinking_level": settings.gemini_extraction_thinking_level,
        "plan_thinking_level": settings.gemini_plan_thinking_level,
        "results": [],
    }

    for pdf_path in targets:
        if not pdf_path.is_file():
            print(f"Skipping missing file: {pdf_path}", file=sys.stderr)
            continue

        t0 = time.perf_counter()
        inspection = inspect_pdf(str(pdf_path))
        raw = run_extraction(str(pdf_path), inspection=inspection)
        normalized = normalize_extraction(raw, source="mock_api", pdf_filename=pdf_path.name)
        grounding = ground_directives_against_pdf(
            normalized.get("directives") or [],
            pages_text=raw.get("pages_text") or inspection.pages_text,
            extraction_mode=raw.get("extraction_mode") or "text",
        )
        plans = generate_action_plans_for_case(normalized)
        total_seconds = round(time.perf_counter() - t0, 2)

        directives = normalized.get("directives") or []
        tokens_in = int(raw.get("tokens_in") or 0) + sum(int(p.get("tokens_in") or 0) for p in plans)
        tokens_out = int(raw.get("tokens_out") or 0) + sum(int(p.get("tokens_out") or 0) for p in plans)
        llm_plans = sum(1 for p in plans if p.get("generation_source") == "llm")
        ambiguous = sum(1 for d in directives if d.get("ambiguity_flag"))

        print(
            f"{pdf_path.name:<12} {inspection.page_count:>5} {raw.get('extraction_mode', 'text'):<10} "
            f"{len(directives):>4} {grounding.verified:>3} {grounding.relocated:>3} "
            f"{grounding.ungrounded:>3} {ambiguous:>3} {llm_plans:>3} "
            f"{tokens_in:>7} {tokens_out:>6} {total_seconds:>8.2f}"
        )

        # Strip huge raw page text before saving JSON report
        raw_summary = {k: v for k, v in normalized.items() if k != "pages_text"}
        raw_summary["action_plans"] = plans
        raw_summary["metrics"] = {
            "page_count": inspection.page_count,
            "pages_extracted": inspection.pages_extracted,
            "truncated": inspection.truncated,
            "extraction_seconds": raw.get("extraction_seconds"),
            "total_seconds": total_seconds,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "grounding": {
                "verified": grounding.verified,
                "relocated": grounding.relocated,
                "ungrounded": grounding.ungrounded,
                "skipped": grounding.skipped,
            },
            "llm_plans": llm_plans,
            "fallback_plans": len(plans) - llm_plans,
            "ambiguous_directives": ambiguous,
        }
        report["results"].append({"pdf": pdf_path.name, **raw_summary})

    out_dir = BACKEND_DIR / "benchmarks"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_file = out_dir / f"benchmark_{stamp}.json"
    out_file.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("-" * 108)
    print(f"Saved detailed benchmark report to {out_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
