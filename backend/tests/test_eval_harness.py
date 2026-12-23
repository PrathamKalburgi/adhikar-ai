from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = BACKEND_DIR / "scripts"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

GOLD_PATH = BACKEND_DIR / "evals" / "gold_cases.json"


def _load_benchmark_module():
    import benchmark_pipeline  # noqa: PLC0415

    return benchmark_pipeline


def test_gold_cases_json_exists_and_valid_schema():
    assert GOLD_PATH.is_file(), f"Missing gold eval file: {GOLD_PATH}"
    data = json.loads(GOLD_PATH.read_text(encoding="utf-8"))

    assert isinstance(data.get("version"), str) and data["version"].strip()
    assert isinstance(data.get("notes"), str)
    assert "case2.pdf" in data["notes"]
    assert "case3.pdf" in data["notes"]

    cases = data.get("cases")
    assert isinstance(cases, list) and len(cases) >= 2

    by_pdf = {c["pdf"]: c for c in cases}
    assert "case4.pdf" in by_pdf
    assert "case1.pdf" in by_pdf

    case4 = by_pdf["case4.pdf"]
    assert case4["case_number"] == "W.P. No. 14690/2017"
    assert case4["court"] == "High Court of Karnataka at Bengaluru"
    assert case4["date_of_order"] == "2017-05-31"
    assert case4["expected_directives"] == []
    assert case4["negative_case"] is True

    case1 = by_pdf["case1.pdf"]
    assert case1["case_number"] == "COM.A.P.No.139/2024"
    assert (
        case1["court"]
        == "Court of LXXXIII Addl. City Civil & Sessions Judge, Commercial Court, Bengaluru (CCH-84)"
    )
    assert case1["date_of_order"] == "2025-01-20"
    assert case1["negative_case"] is False
    assert len(case1["expected_directives"]) == 1

    d1 = case1["expected_directives"][0]
    assert "soft copy" in d1["directive_text"].lower()
    assert "email" in d1["directive_text"].lower()
    assert d1["deadline"] is None
    assert d1["entity_keywords"] == ["court office", "office", "commercial court"]
    assert d1["required_polarity"] == []
    assert d1["source_page"] == 20


def test_score_case_result_perfect_match():
    bp = _load_benchmark_module()
    gold = {
        "pdf": "case1.pdf",
        "negative_case": False,
        "expected_directives": [
            {
                "directive_text": "Issue a soft copy of the judgment to both sides by email, if email addresses are furnished.",
                "deadline": "2025-02-20",
                "entity_keywords": ["court office", "office", "commercial court"],
                "required_polarity": [],
                "source_page": 20,
            }
        ],
    }
    result = {
        "pdf": "case1.pdf",
        "directives": [
            {
                "directive_text": "Office to issue soft copy of this judgment to both sides by email, if furnished.",
                "deadline_resolved": "2025-02-20",
                "responsible_entities": ["Court Office (Commercial Court, Bengaluru)"],
                "responsible_entity": "Court Office (Commercial Court, Bengaluru)",
                "source_page": 20,
            }
        ],
    }

    score = bp.score_case_result(result, gold)
    assert score["tp"] == 1
    assert score["fp"] == 0
    assert score["fn"] == 0
    assert score["precision"] == pytest.approx(1.0)
    assert score["recall"] == pytest.approx(1.0)
    assert score["f1"] == pytest.approx(1.0)
    assert score["negative_case_false_positives"] == 0
    assert score["deadline_checked"] == 1
    assert score["deadline_matches"] == 1
    assert score["deadline_exact_match"] == pytest.approx(1.0)
    assert score["entity_checked"] == 1
    assert score["entity_matches"] == 1
    assert score["entity_recall"] == pytest.approx(1.0)
    assert score["negation_mismatches"] == 0
    assert score["negation_preserved"] is True


def test_score_case_result_negative_case_zero_and_false_positive():
    bp = _load_benchmark_module()
    gold = {
        "pdf": "case4.pdf",
        "negative_case": True,
        "expected_directives": [],
    }

    clean = bp.score_case_result({"pdf": "case4.pdf", "directives": []}, gold)
    assert clean["negative_case"] is True
    assert clean["tp"] == 0
    assert clean["fp"] == 0
    assert clean["fn"] == 0
    assert clean["negative_case_false_positives"] == 0
    assert clean["precision"] == pytest.approx(1.0)
    assert clean["recall"] == pytest.approx(1.0)
    assert clean["f1"] == pytest.approx(1.0)

    noisy = bp.score_case_result(
        {
            "pdf": "case4.pdf",
            "directives": [
                {
                    "directive_text": "Dispose of representation within four weeks.",
                    "responsible_entity": "BBMP",
                    "deadline_resolved": None,
                }
            ],
        },
        gold,
    )
    assert noisy["negative_case"] is True
    assert noisy["tp"] == 0
    assert noisy["fp"] == 1
    assert noisy["fn"] == 0
    assert noisy["negative_case_false_positives"] == 1
    assert noisy["precision"] == pytest.approx(0.0)
    assert noisy["f1"] == pytest.approx(0.0)


def test_score_case_result_catches_negation_flip_and_required_polarity():
    bp = _load_benchmark_module()
    gold = {
        "pdf": "neg_test.pdf",
        "negative_case": False,
        "expected_directives": [
            {
                "directive_text": "Do not demolish the disputed building until disposal of the writ petition.",
                "deadline": None,
                "entity_keywords": ["bbmp"],
                "required_polarity": ["not"],
                "source_page": 4,
            }
        ],
    }
    flipped = {
        "pdf": "neg_test.pdf",
        "directives": [
            {
                "directive_text": "Demolish the disputed building until disposal of the writ petition.",
                "deadline_resolved": None,
                "responsible_entities": ["BBMP"],
                "responsible_entity": "BBMP",
                "source_page": 4,
            }
        ],
    }

    score = bp.score_case_result(flipped, gold)
    assert score["tp"] == 1
    assert score["negation_checked"] == 1
    assert score["negation_mismatches"] == 1
    assert score["negation_preserved"] is False


def test_score_case_result_missing_directive_fn_and_zero_recall():
    bp = _load_benchmark_module()
    gold = {
        "pdf": "miss.pdf",
        "negative_case": False,
        "expected_directives": [
            {
                "directive_text": "Submit a detailed compliance affidavit to the Registrar General.",
                "deadline": "2025-03-01",
                "entity_keywords": ["registrar"],
                "required_polarity": [],
                "source_page": 8,
            }
        ],
    }
    score = bp.score_case_result({"pdf": "miss.pdf", "directives": []}, gold)
    assert score["tp"] == 0
    assert score["fp"] == 0
    assert score["fn"] == 1
    assert score["recall"] == pytest.approx(0.0)
    assert score["f1"] == pytest.approx(0.0)


def test_score_case_result_token_overlap_and_entity_fallback():
    bp = _load_benchmark_module()
    gold = {
        "pdf": "overlap.pdf",
        "negative_case": False,
        "expected_directives": [
            {
                "directive_text": "BBMP shall clear storm water drains before monsoon onset.",
                "deadline": "2025-05-31",
                "entity_keywords": ["municipal", "bbmp"],
                "required_polarity": [],
                "source_page": 2,
            }
        ],
    }
    result = {
        "pdf": "overlap.pdf",
        "directives": [
            {
                "directive_text": "Clear storm water drains before monsoon onset across the ward.",
                "deadline_resolved": "2025-06-15",
                "responsible_entity": "Bruhat Bengaluru Mahanagara Palike (BBMP)",
                "source_page": 2,
            }
        ],
    }

    score = bp.score_case_result(result, gold)
    assert score["tp"] == 1
    assert score["deadline_checked"] == 1
    assert score["deadline_matches"] == 0
    assert score["deadline_exact_match"] == pytest.approx(0.0)
    assert score["entity_checked"] == 1
    assert score["entity_matches"] == 1
    assert score["entity_recall"] == pytest.approx(1.0)


def test_aggregate_eval_metrics_computes_micro_macro_and_negative_fp():
    bp = _load_benchmark_module()
    s1 = bp.score_case_result(
        {
            "pdf": "c1.pdf",
            "directives": [
                {
                    "directive_text": "Issue soft copy of judgment by email.",
                    "deadline_resolved": None,
                    "responsible_entities": ["Court Office"],
                }
            ],
        },
        {
            "pdf": "c1.pdf",
            "negative_case": False,
            "expected_directives": [
                {
                    "directive_text": "Issue soft copy of judgment by email.",
                    "deadline": None,
                    "entity_keywords": ["court office"],
                    "required_polarity": [],
                }
            ],
        },
    )
    s2 = bp.score_case_result(
        {
            "pdf": "c2.pdf",
            "directives": [
                {
                    "directive_text": "Pay compensation within two weeks.",
                    "deadline_resolved": "2025-01-15",
                    "responsible_entity": "Revenue Dept",
                }
            ],
        },
        {
            "pdf": "c2.pdf",
            "negative_case": True,
            "expected_directives": [],
        },
    )
    s3 = bp.score_case_result(
        {"pdf": "c3.pdf", "directives": []},
        {
            "pdf": "c3.pdf",
            "negative_case": False,
            "expected_directives": [
                {
                    "directive_text": "Do not cut heritage trees on the road stretch.",
                    "deadline": None,
                    "entity_keywords": ["forest"],
                    "required_polarity": ["not"],
                }
            ],
        },
    )

    agg = bp.aggregate_eval_metrics([s1, s2, s3])
    assert agg["cases_evaluated"] == 3
    assert agg["negative_cases"] == 1
    assert agg["negative_case_false_positives"] == 1
    assert agg["tp"] == 1
    assert agg["fp"] == 1
    assert agg["fn"] == 1
    assert agg["micro_precision"] == pytest.approx(0.5)
    assert agg["micro_recall"] == pytest.approx(0.5)
    assert agg["micro_f1"] == pytest.approx(0.5)
    assert agg["macro_precision"] == pytest.approx((1.0 + 0.0 + 0.0) / 3.0, abs=1e-4)
    assert agg["macro_recall"] == pytest.approx((1.0 + 1.0 + 0.0) / 3.0, abs=1e-4)
    assert agg["macro_f1"] == pytest.approx((1.0 + 0.0 + 0.0) / 3.0, abs=1e-4)
    assert agg["deadline_checked"] == 1
    assert agg["deadline_matches"] == 1
    assert agg["entity_checked"] == 1
    assert agg["entity_matches"] == 1
    assert agg["entity_recall"] == pytest.approx(1.0)
    assert agg["negation_checked"] == 1
    assert agg["negation_mismatches"] == 0
    assert agg["negation_preservation_rate"] == pytest.approx(1.0)


def test_score_case_result_catches_implicit_negation_flip_without_required_polarity():
    bp = _load_benchmark_module()
    gold = {
        "pdf": "implicit_neg.pdf",
        "negative_case": False,
        "expected_directives": [
            {
                "directive_text": "Do not cut trees in the notified park area.",
                "deadline": None,
                "entity_keywords": ["forest"],
                "required_polarity": [],
            }
        ],
    }
    flipped = {
        "pdf": "implicit_neg.pdf",
        "directives": [
            {
                "directive_text": "Cut trees in the notified park area.",
                "deadline_resolved": None,
                "responsible_entity": "Forest Department",
            }
        ],
    }
    score = bp.score_case_result(flipped, gold)
    assert score["tp"] == 1
    assert score["negation_mismatches"] == 1
    assert score["negation_preserved"] is False


def test_run_single_pdf_passes_page_numbers_and_runs_targeted_repair(tmp_path: Path):
    from types import SimpleNamespace
    from unittest.mock import patch

    bp = _load_benchmark_module()
    fake_pdf = tmp_path / "sample.pdf"
    fake_pdf.write_bytes(b"%PDF-1.4\n")

    inspection = SimpleNamespace(
        page_count=10,
        pages_extracted=2,
        truncated=True,
        is_scanned=False,
        pages_text=["page 1 text", "page 10 text"],
        vision_pages=[],
        pages=[
            SimpleNamespace(page_number=1, text="page 1 text"),
            SimpleNamespace(page_number=10, text="page 10 text"),
        ],
    )
    raw = {
        "case_id": "WP-1-2025",
        "court": "High Court of Karnataka",
        "date_of_order": "2025-01-10",
        "page_count": 10,
        "truncated": True,
        "extraction_mode": "text",
        "model_used": "gemini-helium",
        "tokens_in": 100,
        "tokens_out": 20,
        "extraction_seconds": 0.5,
        "pages_text": ["page 1 text", "page 10 text"],
        "directives": [
            {
                "directive_text": "Submit report within 2 weeks.",
                "responsible_entities": ["BBMP"],
                "responsible_entity": "BBMP",
                "directive_kind": "operative",
                "deadline_raw": "within 2 weeks",
                "appeal_flag": False,
                "ambiguity_flag": False,
                "source_page": 10,
                "source_quote": "wrong quote not in pdf",
                "confidence": {
                    "directive_text": 0.9,
                    "responsible_entity": 0.9,
                    "deadline": 0.9,
                    "overall": 0.9,
                },
            }
        ],
    }

    grounding_calls: list[list[int] | None] = []
    grounding_vision_calls: list[object] = []

    def fake_ground(directives, *, pages_text, extraction_mode, page_numbers=None, vision_pages=None):
        grounding_calls.append(page_numbers)
        grounding_vision_calls.append(vision_pages)
        stats = SimpleNamespace(verified=0, relocated=0, ungrounded=0, skipped=0)
        for d in directives:
            if d.get("source_quote") == "wrong quote not in pdf":
                d["grounding_status"] = "ungrounded"
                stats.ungrounded += 1
            else:
                d["grounding_status"] = "verified"
                stats.verified += 1
        return stats

    def fake_repair(pdf_path, *, pages_text, failed_directives, is_empty_order, inspection):
        assert not is_empty_order
        assert len(failed_directives) == 1
        return {
            "repaired": [
                {
                    **failed_directives[0],
                    "source_quote": "page 10 text",
                }
            ],
            "model_used": "gemini-helium",
            "tokens_in": 50,
            "tokens_out": 15,
        }

    with (
        patch.object(bp, "inspect_pdf", return_value=inspection),
        patch.object(bp, "run_extraction", return_value=raw),
        patch.object(bp, "ground_directives_against_pdf", side_effect=fake_ground),
        patch.object(bp, "run_targeted_repair", side_effect=fake_repair),
        patch.object(
            bp,
            "generate_action_plans_for_case",
            return_value=[{"generation_source": "llm", "tokens_in": 10, "tokens_out": 5}],
        ),
    ):
        entry = bp.run_single_pdf(fake_pdf)

    assert grounding_calls == [[1, 10], [1, 10]]
    assert grounding_vision_calls == [None, None]
    metrics = entry["metrics"]
    assert metrics["truncated"] is True
    assert metrics["repaired_directives"] == 1
    assert metrics["grounding"]["verified"] == 1
    assert metrics["grounding"]["ungrounded"] == 0
    assert metrics["tokens_in"] == 160
    assert metrics["tokens_out"] == 40
    assert metrics["fallback_plans"] == 0
    assert metrics["warnings_count"] == 0


def test_main_eval_fault_isolation_writes_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    from unittest.mock import patch

    bp = _load_benchmark_module()
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()
    (pdf_dir / "a_fail.pdf").write_bytes(b"%PDF-1.4\n")
    (pdf_dir / "b_ok.pdf").write_bytes(b"%PDF-1.4\n")

    gold_file = tmp_path / "gold.json"
    gold_file.write_text(
        json.dumps(
            {
                "version": "1.0",
                "cases": [
                    {
                        "pdf": "b_ok.pdf",
                        "negative_case": True,
                        "expected_directives": [],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    fake_settings = type(
        "FakeSettings",
        (),
        {
            "gemini_api_key": "test-key",
            "mock_pdfs_dir": pdf_dir,
            "gemini_model": "gemini-helium",
            "gemini_extraction_thinking_level": "medium",
            "gemini_fallback_models_list": [],
            "gemini_plan_model": "gemini-flash",
            "gemini_plan_thinking_level": "minimal",
            "action_plan_max_workers": 2,
        },
    )()

    def fake_run_single(path: Path):
        if path.name == "a_fail.pdf":
            raise RuntimeError("boom")
        return {
            "pdf": path.name,
            "directives": [],
            "metrics": {
                "page_count": 3,
                "extraction_mode": "text",
                "model_used": "gemini-helium",
                "truncated": False,
                "grounding": {"verified": 0, "relocated": 0, "ungrounded": 0, "skipped": 0},
                "repaired_directives": 0,
                "ambiguous_directives": 0,
                "llm_plans": 0,
                "fallback_plans": 0,
                "warnings_count": 0,
                "tokens_in": 10,
                "tokens_out": 2,
                "total_seconds": 0.1,
            },
        }

    monkeypatch.setattr(bp, "BACKEND_DIR", tmp_path)
    monkeypatch.setattr(sys, "argv", ["benchmark_pipeline.py", "--eval", "--gold-file", str(gold_file)])

    with (
        patch.object(bp, "get_settings", return_value=fake_settings),
        patch.object(bp, "reset_settings_cache"),
        patch.object(bp, "run_single_pdf", side_effect=fake_run_single),
    ):
        rc = bp.main()

    assert rc == 1
    captured = capsys.readouterr()
    for col in ("Model", "Trunc", "Rep", "FB", "Warn"):
        assert col in captured.out
    assert "a_fail.pdf" in captured.err
    assert "Eval summary (1 labeled case(s))" in captured.out

    reports = list((tmp_path / "benchmarks").glob("benchmark_*.json"))
    assert len(reports) == 1
    saved = json.loads(reports[0].read_text(encoding="utf-8"))
    assert len(saved["results"]) == 2
    assert saved["results"][0]["error"] == "boom"
    assert saved["eval"]["summary"]["negative_case_false_positives"] == 0


def test_aggregate_eval_metrics_empty_returns_zero_micro_and_macro():
    bp = _load_benchmark_module()
    agg = bp.aggregate_eval_metrics([])
    assert agg["cases_evaluated"] == 0
    assert agg["micro_precision"] == pytest.approx(0.0)
    assert agg["micro_recall"] == pytest.approx(0.0)
    assert agg["micro_f1"] == pytest.approx(0.0)
    assert agg["macro_precision"] == pytest.approx(0.0)
    assert agg["macro_recall"] == pytest.approx(0.0)
    assert agg["macro_f1"] == pytest.approx(0.0)
