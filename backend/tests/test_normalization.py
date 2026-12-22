from __future__ import annotations

from datetime import date

from normalization.date_standardizer import parse_iso_date, standardize_deadline
from normalization.entity_resolution import resolve_entity
from normalization.validator import validate_and_flag, validate_directive


class TestDateStandardizer:
    def test_relative_deadlines_anchored_to_order_date(self):
        order_date = date(2024, 1, 31)
        assert standardize_deadline("within two weeks", reference_date=order_date) == "2024-02-14"
        assert standardize_deadline("within 10 days", reference_date=order_date) == "2024-02-10"
        # Calendar-exact month addition (Jan 31 + 1 month -> Feb 29 in leap year 2024)
        assert standardize_deadline("within one month", reference_date=order_date) == "2024-02-29"
        assert standardize_deadline("within a fortnight", reference_date=order_date) == "2024-02-14"
        assert standardize_deadline("within 1 year", reference_date=order_date) == "2025-01-31"
        assert standardize_deadline("six weeks from the date of this order", reference_date=order_date) == "2024-03-13"

    def test_urgent_phrases(self):
        ref = date(2025, 5, 1)
        assert standardize_deadline("forthwith", reference_date=ref) == "2025-05-08"
        assert standardize_deadline("immediately", reference_date=ref) == "2025-05-08"

    def test_explicit_and_indian_formats(self):
        assert standardize_deadline("2025-06-30") == "2025-06-30"
        assert standardize_deadline("on or before 30.06.2025") == "2025-06-30"
        assert standardize_deadline("by 15/08/2025") == "2025-08-15"
        assert standardize_deadline("on or before 31st March, 2025") == "2025-03-31"
        assert standardize_deadline("March 31, 2025") == "2025-03-31"

    def test_rejects_impossible_dates_and_empty(self):
        assert parse_iso_date("2024-02-31") is None
        assert standardize_deadline("2024-02-31") is None
        assert standardize_deadline("31.02.2025") is None
        assert standardize_deadline("") is None
        assert standardize_deadline(None) is None


class TestEntityResolution:
    def test_word_boundaries_prevent_false_positives(self):
        # Previously "dc" matched inside "education" and "cp" inside "concept"
        resolved_edu, amb_edu = resolve_entity("State Board of Higher Technical Training")
        assert resolved_edu == "State Board of Higher Technical Training"
        assert amb_edu is True

        resolved_concept, amb_concept = resolve_entity("Municipal Concept Authority")
        assert resolved_concept == "Municipal Concept Authority"
        assert amb_concept is True

        resolved_med, amb_med = resolve_entity("Medical Research Council")
        assert resolved_med == "Medical Research Council"
        assert amb_med is True

    def test_longest_specific_match_wins(self):
        resolved_dcp, amb_dcp = resolve_entity("Office of the DCP, Bengaluru")
        assert resolved_dcp == "Deputy Commissioner of Police"
        assert amb_dcp is False

        resolved_kspcb, amb_kspcb = resolve_entity("KSPCB Member Secretary")
        assert resolved_kspcb == "Karnataka State Pollution Control Board"
        assert amb_kspcb is False

    def test_exact_and_prefixed_matches(self):
        assert resolve_entity("BBMP") == ("Bruhat Bengaluru Mahanagara Palike", False)
        assert resolve_entity("Respondent No. 2 BBMP") == ("Bruhat Bengaluru Mahanagara Palike", False)
        assert resolve_entity("Bruhat Bengaluru Mahanagara Palike") == ("Bruhat Bengaluru Mahanagara Palike", False)
        assert resolve_entity(None) == (None, True)


class TestValidator:
    def test_valid_directive(self):
        directive = {
            "directive_text": "File status report within two weeks.",
            "confidence": {"overall": 0.92, "deadline": 0.85},
            "source_page": 2,
            "deadline_resolved": "2025-06-30",
        }
        assert validate_directive(directive, page_count=5) is True

    def test_rejects_booleans_nan_and_out_of_range(self):
        for bad_score in (True, False, -0.1, 1.5, float("nan"), float("inf"), "0.9"):
            d = {
                "directive_text": "Valid text",
                "confidence": {"overall": bad_score},
                "source_page": 1,
            }
            assert validate_directive(d) is False

        d_bool_page = {
            "directive_text": "Valid text",
            "confidence": {"overall": 0.9},
            "source_page": True,
        }
        assert validate_directive(d_bool_page) is False

    def test_rejects_page_out_of_bounds_and_invalid_calendar_date(self):
        d = {
            "directive_text": "Comply with order.",
            "confidence": {"overall": 0.8},
            "source_page": 12,
            "deadline_resolved": "2024-02-31",
            "ambiguity_flag": False,
            "ambiguity_reason": None,
        }
        flagged = validate_and_flag(d, page_count=5)
        assert flagged["ambiguity_flag"] is True
        assert "1-5" in flagged["ambiguity_reason"]
        assert "2024-02-31" in flagged["ambiguity_reason"]
