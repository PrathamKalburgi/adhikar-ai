"""Benchmark and evaluate AdhikarAI AI Pipeline v3 on mock court judgments.

Usage (from backend/):
    .venv\\Scripts\\python.exe scripts\\benchmark_pipeline.py
    .venv\\Scripts\\python.exe scripts\\benchmark_pipeline.py --cases case1.pdf case4.pdf
    .venv\\Scripts\\python.exe scripts\\benchmark_pipeline.py --eval
    .venv\\Scripts\\python.exe scripts\\benchmark_pipeline.py --eval --gold-file evals\\gold_cases.json
"""
from __future__ import annotations

import argparse
import copy
import difflib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from core.config import get_settings, reset_settings_cache  # noqa: E402
from services.action_plan_service import generate_action_plans_for_case  # noqa: E402
from services.extraction_service import (  # noqa: E402
    inspect_pdf,
    run_extraction,
    run_targeted_repair,
)
from services.grounding_service import ground_directives_against_pdf  # noqa: E402
from services.job_service import (  # noqa: E402
    _DISMISSAL_RE,
    _GROUNDING_RANK,
    _directive_needs_repair,
    _fixed_metadata_gap,
    _merge_repaired_directives,
    _recompute_grounding_stats,
)
from services.normalization_service import normalize_extraction  # noqa: E402

DEFAULT_GOLD_FILE = BACKEND_DIR / "evals" / "gold_cases.json"
MATCH_THRESHOLD = 0.45

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_NEGATION_TOKENS = frozenset(
    {
        "not",
        "no",
        "nor",
        "never",
        "without",
        "unless",
        "except",
        "none",
        "stay",
        "stayed",
        "restrain",
        "restrained",
        "refrain",
        "prohibit",
        "prohibited",
        "forbid",
        "forbidden",
        "stop",
        "cease",
        "dismiss",
        "dismissed",
        "withdrawn",
        "rejected",
        "refused",
        "exempt",
    }
)


def _normalize_text(text: Any) -> str:
    if not isinstance(text, str):
        return ""
    return " ".join(_TOKEN_RE.findall(text.lower()))


def _token_set(text: Any) -> set[str]:
    norm = _normalize_text(text)
    return set(norm.split()) if norm else set()


def _directive_similarity(expected_text: str, predicted_text: str) -> tuple[float, float, float]:
    exp_norm = _normalize_text(expected_text)
    pred_norm = _normalize_text(predicted_text)
    if not exp_norm or not pred_norm:
        return 0.0, 0.0, 0.0

    seq_ratio = difflib.SequenceMatcher(None, exp_norm, pred_norm).ratio()
    exp_tokens = set(exp_norm.split())
    pred_tokens = set(pred_norm.split())
    union = exp_tokens | pred_tokens
    token_overlap = (len(exp_tokens & pred_tokens) / len(union)) if union else 0.0
    return seq_ratio, token_overlap, max(seq_ratio, token_overlap)


def _clean_deadline(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    return str(value)


def _entity_haystack(predicted: dict[str, Any]) -> str:
    parts: list[str] = []
    entities = predicted.get("responsible_entities")
    if isinstance(entities, list):
        parts.extend(str(item).strip().lower() for item in entities if isinstance(item, str) and item.strip())
    single = predicted.get("responsible_entity")
    if isinstance(single, str) and single.strip():
        parts.append(single.strip().lower())
    return " | ".join(parts)


def _check_polarity_preserved(expected: dict[str, Any], predicted: dict[str, Any]) -> bool:
    exp_tokens = _token_set(expected.get("directive_text"))
    pred_tokens = _token_set(predicted.get("directive_text"))

    required = [
        tok.strip().lower()
        for tok in (expected.get("required_polarity") or [])
        if isinstance(tok, str) and tok.strip()
    ]
    if required and any(tok not in pred_tokens for tok in required):
        return False

    exp_has_neg = bool(exp_tokens & _NEGATION_TOKENS)
    pred_has_neg = bool(pred_tokens & _NEGATION_TOKENS)
    return exp_has_neg == pred_has_neg


def _safe_prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    if tp == 0 and fp == 0 and fn == 0:
        return 1.0, 1.0, 1.0
    precision = (tp / (tp + fp)) if (tp + fp) > 0 else 0.0
    recall = (tp / (tp + fn)) if (tp + fn) > 0 else (1.0 if fn == 0 else 0.0)
    f1 = ((2 * precision * recall) / (precision + recall)) if (precision + recall) > 0 else 0.0
    return precision, recall, f1


def score_case_result(result: dict[str, Any], gold: dict[str, Any]) -> dict[str, Any]:
    """Score one pipeline result dict against one gold-labeled case entry."""
    expected = list(gold.get("expected_directives") or [])
    predicted = list(result.get("directives") or [])
    negative_case = bool(gold.get("negative_case") or len(expected) == 0)

    candidates: list[tuple[float, float, float, int, int]] = []
    for exp_idx, exp_dir in enumerate(expected):
        for pred_idx, pred_dir in enumerate(predicted):
            seq_ratio, token_overlap, best = _directive_similarity(
                str(exp_dir.get("directive_text") or ""),
                str(pred_dir.get("directive_text") or ""),
            )
            if seq_ratio >= MATCH_THRESHOLD or token_overlap >= MATCH_THRESHOLD:
                candidates.append((best, seq_ratio, token_overlap, exp_idx, pred_idx))

    candidates.sort(key=lambda item: item[0], reverse=True)
    used_exp: set[int] = set()
    used_pred: set[int] = set()
    matches: list[dict[str, Any]] = []

    deadline_checked = 0
    deadline_matches = 0
    entity_checked = 0
    entity_matches = 0
    negation_checked = 0
    negation_mismatches = 0

    for best, seq_ratio, token_overlap, exp_idx, pred_idx in candidates:
        if exp_idx in used_exp or pred_idx in used_pred:
            continue
        used_exp.add(exp_idx)
        used_pred.add(pred_idx)
        exp_dir = expected[exp_idx]
        pred_dir = predicted[pred_idx]

        deadline_checked += 1
        exp_dl = _clean_deadline(exp_dir.get("deadline"))
        pred_dl = _clean_deadline(
            pred_dir.get("deadline_resolved")
            if "deadline_resolved" in pred_dir
            else pred_dir.get("deadline")
        )
        dl_ok = exp_dl == pred_dl
        if dl_ok:
            deadline_matches += 1

        keywords = [
            kw.strip().lower()
            for kw in (exp_dir.get("entity_keywords") or [])
            if isinstance(kw, str) and kw.strip()
        ]
        ent_ok: Optional[bool] = None
        if keywords:
            entity_checked += 1
            haystack = _entity_haystack(pred_dir)
            ent_ok = any(kw in haystack for kw in keywords)
            if ent_ok:
                entity_matches += 1

        negation_checked += 1
        neg_ok = _check_polarity_preserved(exp_dir, pred_dir)
        if not neg_ok:
            negation_mismatches += 1

        matches.append(
            {
                "expected_index": exp_idx,
                "predicted_index": pred_idx,
                "score": round(best, 4),
                "sequence_ratio": round(seq_ratio, 4),
                "token_overlap": round(token_overlap, 4),
                "deadline_match": dl_ok,
                "entity_match": ent_ok,
                "negation_preserved": neg_ok,
            }
        )

    tp = len(matches)
    fp = len(predicted) - tp
    fn = len(expected) - tp
    precision, recall, f1 = _safe_prf(tp, fp, fn)
    neg_fp = len(predicted) if negative_case else 0

    return {
        "pdf": gold.get("pdf") or result.get("pdf"),
        "negative_case": negative_case,
        "expected_count": len(expected),
        "predicted_count": len(predicted),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "negative_case_false_positives": neg_fp,
        "deadline_checked": deadline_checked,
        "deadline_matches": deadline_matches,
        "deadline_exact_match": round(deadline_matches / deadline_checked, 4) if deadline_checked else None,
        "entity_checked": entity_checked,
        "entity_matches": entity_matches,
        "entity_recall": round(entity_matches / entity_checked, 4) if entity_checked else None,
        "negation_checked": negation_checked,
        "negation_mismatches": negation_mismatches,
        "negation_preserved": negation_mismatches == 0,
        "matches": matches,
    }


def aggregate_eval_metrics(case_scores: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate per-case eval scores into micro/macro precision, recall, F1, and quality rates."""
    count = len(case_scores)
    total_tp = sum(int(c.get("tp") or 0) for c in case_scores)
    total_fp = sum(int(c.get("fp") or 0) for c in case_scores)
    total_fn = sum(int(c.get("fn") or 0) for c in case_scores)

    micro_p, micro_r, micro_f1 = _safe_prf(total_tp, total_fp, total_fn) if count else (0.0, 0.0, 0.0)
    macro_p = (sum(float(c.get("precision") or 0.0) for c in case_scores) / count) if count else 0.0
    macro_r = (sum(float(c.get("recall") or 0.0) for c in case_scores) / count) if count else 0.0
    macro_f1 = (sum(float(c.get("f1") or 0.0) for c in case_scores) / count) if count else 0.0

    neg_cases = sum(1 for c in case_scores if c.get("negative_case"))
    neg_fp = sum(int(c.get("negative_case_false_positives") or 0) for c in case_scores)

    dl_checked = sum(int(c.get("deadline_checked") or 0) for c in case_scores)
    dl_matches = sum(int(c.get("deadline_matches") or 0) for c in case_scores)
    ent_checked = sum(int(c.get("entity_checked") or 0) for c in case_scores)
    ent_matches = sum(int(c.get("entity_matches") or 0) for c in case_scores)
    neg_checked = sum(int(c.get("negation_checked") or 0) for c in case_scores)
    neg_mismatches = sum(int(c.get("negation_mismatches") or 0) for c in case_scores)

    return {
        "cases_evaluated": count,
        "negative_cases": neg_cases,
        "negative_case_false_positives": neg_fp,
        "tp": total_tp,
        "fp": total_fp,
        "fn": total_fn,
        "micro_precision": round(micro_p, 4),
        "micro_recall": round(micro_r, 4),
        "micro_f1": round(micro_f1, 4),
        "macro_precision": round(macro_p, 4),
        "macro_recall": round(macro_r, 4),
        "macro_f1": round(macro_f1, 4),
        "deadline_checked": dl_checked,
        "deadline_matches": dl_matches,
        "deadline_exact_match_rate": round(dl_matches / dl_checked, 4) if dl_checked else None,
        "entity_checked": ent_checked,
        "entity_matches": ent_matches,
        "entity_recall": round(ent_matches / ent_checked, 4) if ent_checked else None,
        "negation_checked": neg_checked,
        "negation_mismatches": neg_mismatches,
        "negation_preservation_rate": (
            round((neg_checked - neg_mismatches) / neg_checked, 4) if neg_checked else None
        ),
    }


def load_gold_cases(gold_path: Path) -> dict[str, dict[str, Any]]:
    payload = json.loads(gold_path.read_text(encoding="utf-8"))
    cases = payload.get("cases") or []
    return {
        str(entry["pdf"]): entry
        for entry in cases
        if isinstance(entry, dict) and entry.get("pdf")
    }


def _nullify_out_of_range_source_pages(directives: list[dict[str, Any]], page_count: Any) -> None:
    if not isinstance(page_count, int) or isinstance(page_count, bool) or page_count < 1:
        return
    for d in directives:
        sp = d.get("source_page")
        if sp is not None and (isinstance(sp, bool) or not isinstance(sp, int) or sp < 1 or sp > page_count):
            d["source_page"] = None
            d["ambiguity_flag"] = True
            existing_reason = (d.get("ambiguity_reason") or "").strip()
            if "outside document range" not in existing_reason:
                reason = f"Source page '{sp}' is outside document range (1-{page_count})."
                d["ambiguity_reason"] = f"{existing_reason} {reason}".strip()


def run_single_pdf(pdf_path: Path) -> dict[str, Any]:
    """Run inspection, extraction, normalization, grounding, targeted repair, and planning for one PDF."""
    t0 = time.perf_counter()
    inspection = inspect_pdf(str(pdf_path))
    raw = run_extraction(str(pdf_path), inspection=inspection)

    tokens_in = int(raw.get("tokens_in") or 0)
    tokens_out = int(raw.get("tokens_out") or 0)
    extraction_mode = raw.get("extraction_mode") or "text"
    truncated = bool(raw.get("truncated", inspection.truncated))

    normalized = normalize_extraction(raw, source="mock_api", pdf_filename=pdf_path.name)
    normalized["truncated"] = truncated

    pages_text = raw.get("pages_text") or inspection.pages_text
    page_numbers: Optional[list[int]] = None
    if inspection.pages and len(inspection.pages) == len(pages_text):
        page_numbers = [p.page_number for p in inspection.pages]

    directives = normalized.get("directives") or []
    vision_pages = (
        raw["assigned_vision_pages"]
        if "assigned_vision_pages" in raw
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

    # Targeted self-repair pass mirroring services.job_service.execute_ingestion_job
    is_empty_order = False
    failing_directives: list[dict[str, Any]] = []
    if not directives:
        tail_source = inspection.pages_text[-2:] if inspection.pages_text else pages_text[-2:]
        if not _DISMISSAL_RE.search("\n".join(tail_source)):
            is_empty_order = True
    else:
        failing_directives = [d for d in directives if _directive_needs_repair(d)]

    repaired_directives = 0
    if is_empty_order or failing_directives:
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
                str(pdf_path),
                pages_text=pages_text,
                failed_directives=failing_directives,
                is_empty_order=is_empty_order,
                inspection=inspection,
            )
        except Exception as repair_exc:
            tokens_in += int(getattr(repair_exc, "tokens_in", 0) or 0)
            tokens_out += int(getattr(repair_exc, "tokens_out", 0) or 0)
            print(
                f"  WARN: targeted repair failed for {pdf_path.name}: {repair_exc}",
                file=sys.stderr,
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
            normalized = normalize_extraction(
                {**normalized, "directives": merged},
                source="mock_api",
                pdf_filename=pdf_path.name,
            )
            normalized["truncated"] = truncated
            directives = normalized.get("directives") or []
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
                    keep_replacement = new_rank > old_rank or (new_rank == old_rank and metadata_fixed)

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
                    normalized["directives"] = directives
                    grounding = _recompute_grounding_stats(directives)

    _nullify_out_of_range_source_pages(
        directives,
        normalized.get("page_count") or inspection.page_count,
    )

    plans = generate_action_plans_for_case(normalized)
    tokens_in += sum(int(p.get("tokens_in") or 0) for p in plans)
    tokens_out += sum(int(p.get("tokens_out") or 0) for p in plans)
    total_seconds = round(time.perf_counter() - t0, 2)

    llm_plans = sum(1 for p in plans if p.get("generation_source") == "llm")
    fallback_plans = sum(1 for p in plans if p.get("generation_source") == "fallback")
    ambiguous = sum(1 for d in directives if d.get("ambiguity_flag"))
    warnings_count = grounding.ungrounded + ambiguous + fallback_plans

    raw_summary = {k: v for k, v in normalized.items() if k != "pages_text"}
    raw_summary["action_plans"] = plans
    raw_summary["metrics"] = {
        "page_count": inspection.page_count,
        "pages_extracted": inspection.pages_extracted,
        "truncated": truncated,
        "model_used": raw.get("model_used") or get_settings().gemini_model,
        "extraction_mode": extraction_mode,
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
        "repaired_directives": repaired_directives,
        "llm_plans": llm_plans,
        "fallback_plans": fallback_plans,
        "ambiguous_directives": ambiguous,
        "warnings_count": warnings_count,
    }
    return {"pdf": pdf_path.name, **raw_summary}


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
    parser.add_argument(
        "--eval",
        action="store_true",
        help="Score results against backend/evals/gold_cases.json (or --gold-file).",
    )
    parser.add_argument(
        "--gold-file",
        default=None,
        help="Path to gold-label JSON file (implies --eval).",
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

    gold_by_pdf: dict[str, dict[str, Any]] = {}
    gold_path: Optional[Path] = None
    if args.eval or args.gold_file:
        gold_path = Path(args.gold_file) if args.gold_file else DEFAULT_GOLD_FILE
        if not gold_path.is_file():
            print(f"ERROR: Gold eval file not found: {gold_path}", file=sys.stderr)
            return 1
        gold_by_pdf = load_gold_cases(gold_path)

    pdf_dir = settings.mock_pdfs_dir
    if args.cases:
        targets = [pdf_dir / name for name in args.cases]
    else:
        targets = sorted(pdf_dir.glob("*.pdf"))

    if not targets:
        print(f"No PDFs found in {pdf_dir}", file=sys.stderr)
        return 1

    line_width = 140
    print(
        f"Benchmarking extraction={settings.gemini_model} "
        f"(thinking={settings.gemini_extraction_thinking_level}, "
        f"fallbacks={settings.gemini_fallback_models_list}), "
        f"plan={settings.gemini_plan_model} "
        f"(thinking={settings.gemini_plan_thinking_level}, "
        f"max_workers={settings.action_plan_max_workers})"
    )
    print("-" * line_width)
    print(
        f"{'PDF':<12} {'Pages':>5} {'Mode':<10} {'Model':<18} {'Trunc':>5} {'Dirs':>4} "
        f"{'Ver':>3} {'Rel':>3} {'Ung':>3} {'Rep':>3} {'Amb':>3} {'LLM':>3} {'FB':>3} {'Warn':>4} "
        f"{'TokIn':>7} {'TokOut':>6} {'Time(s)':>8}"
    )
    print("-" * line_width)

    report: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "model": settings.gemini_model,
        "extraction_thinking_level": settings.gemini_extraction_thinking_level,
        "plan_thinking_level": settings.gemini_plan_thinking_level,
        "results": [],
    }
    eval_case_scores: list[dict[str, Any]] = []
    failed_count = 0

    for pdf_path in targets:
        if not pdf_path.is_file():
            print(f"Skipping missing file: {pdf_path}", file=sys.stderr)
            continue

        try:
            entry = run_single_pdf(pdf_path)
            metrics = entry["metrics"]
            g = metrics["grounding"]
            model_label = str(metrics.get("model_used") or settings.gemini_model)[:18]
            trunc_label = "yes" if metrics.get("truncated") else "no"
            print(
                f"{pdf_path.name:<12} {metrics['page_count']:>5} {metrics['extraction_mode']:<10} "
                f"{model_label:<18} {trunc_label:>5} {len(entry.get('directives') or []):>4} "
                f"{g['verified']:>3} {g['relocated']:>3} {g['ungrounded']:>3} "
                f"{metrics['repaired_directives']:>3} {metrics['ambiguous_directives']:>3} "
                f"{metrics['llm_plans']:>3} {metrics['fallback_plans']:>3} {metrics['warnings_count']:>4} "
                f"{metrics['tokens_in']:>7} {metrics['tokens_out']:>6} {metrics['total_seconds']:>8.2f}"
            )
            if gold_by_pdf and pdf_path.name in gold_by_pdf:
                case_score = score_case_result(entry, gold_by_pdf[pdf_path.name])
                entry["eval"] = case_score
                eval_case_scores.append(case_score)
            report["results"].append(entry)
        except Exception as exc:
            failed_count += 1
            print(f"{pdf_path.name:<12} ERROR: {exc}", file=sys.stderr)
            report["results"].append({"pdf": pdf_path.name, "error": str(exc)})

    if gold_by_pdf:
        summary = aggregate_eval_metrics(eval_case_scores)
        report["eval"] = {
            "gold_file": str(gold_path),
            "summary": summary,
            "cases": eval_case_scores,
        }
        print("-" * line_width)
        print(
            f"Eval summary ({summary['cases_evaluated']} labeled case(s)): "
            f"micro P={summary['micro_precision']:.3f} R={summary['micro_recall']:.3f} F1={summary['micro_f1']:.3f} | "
            f"macro P={summary['macro_precision']:.3f} R={summary['macro_recall']:.3f} F1={summary['macro_f1']:.3f} | "
            f"neg FP={summary['negative_case_false_positives']}/{summary['negative_cases']} | "
            f"negation mismatches={summary['negation_mismatches']}"
        )

    out_dir = BACKEND_DIR / "benchmarks"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_file = out_dir / f"benchmark_{stamp}.json"
    out_file.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("-" * line_width)
    print(f"Saved detailed benchmark report to {out_file}")
    return 1 if failed_count else 0


if __name__ == "__main__":
    raise SystemExit(main())
