from __future__ import annotations

from datetime import date

from normalization.date_standardizer import (
    DeadlineResolution,
    parse_iso_date,
    resolve_deadline,
    standardize_deadline,
)
from normalization.entity_resolution import resolve_entities, resolve_entity
from normalization.validator import validate_and_flag, validate_directive
from services.normalization_service import normalize_extraction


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

    def test_indian_legal_phrasings_and_compound_words(self):
        ref = date(2024, 1, 1)
        assert standardize_deadline("within a period of eight weeks", reference_date=ref) == "2024-02-26"
        assert standardize_deadline("a period of 6 weeks", reference_date=ref) == "2024-02-12"
        assert standardize_deadline("not later than 6 weeks", reference_date=ref) == "2024-02-12"
        assert standardize_deadline("no later than 4 weeks", reference_date=ref) == "2024-01-29"
        assert standardize_deadline("within 4 (four) weeks", reference_date=ref) == "2024-01-29"
        assert standardize_deadline("within three (3) months", reference_date=ref) == "2024-04-01"
        assert standardize_deadline("4 weeks' time", reference_date=ref) == "2024-01-29"
        assert standardize_deadline("two months' time", reference_date=ref) == "2024-03-01"
        assert standardize_deadline("4 weeks time", reference_date=ref) == "2024-01-29"
        assert standardize_deadline("within twenty-one days", reference_date=ref) == "2024-01-22"
        assert standardize_deadline("forty five days", reference_date=ref) == "2024-02-15"
        assert standardize_deadline("thirty-two weeks", reference_date=ref) == "2024-08-12"
        assert standardize_deadline("two weeks", reference_date=ref) == "2024-01-15"
        assert standardize_deadline("30 days", reference_date=ref) == "2024-01-31"
        assert standardize_deadline("six months", reference_date=ref) == "2024-07-01"
        assert standardize_deadline("within one hundred days", reference_date=ref) == "2024-04-10"
        assert standardize_deadline("within one hundred and twenty days", reference_date=ref) == "2024-04-30"
        assert standardize_deadline("within two hundred and forty-five days", reference_date=ref) == "2024-09-02"

    def test_relative_duration_parsed_before_embedded_order_date(self):
        res1 = resolve_deadline("within 6 weeks from the date of order dated 01.02.2020")
        assert isinstance(res1, DeadlineResolution)
        assert res1.resolved_date == "2020-03-14"
        assert res1.anchor_type == "order_date"
        assert res1.is_ambiguous is False

        res2 = resolve_deadline("within one month (order passed on 12.01.2023)")
        assert res2.resolved_date == "2023-02-12"
        assert res2.anchor_type == "order_date"
        assert res2.is_ambiguous is False

    def test_date_ranges_return_end_date(self):
        res1 = resolve_deadline("10.05.2024 to 30.06.2024")
        assert res1.resolved_date == "2024-06-30"
        assert res1.anchor_type == "explicit_date"
        assert res1.is_ambiguous is False

        res2 = resolve_deadline("between 10.05.2024 and 30.06.2024")
        assert res2.resolved_date == "2024-06-30"
        assert res2.anchor_type == "explicit_date"

    def test_receipt_of_copy_next_hearing_event_and_unparsed_anchors(self):
        ref = date(2024, 1, 1)
        res_copy = resolve_deadline("8 weeks from receipt of certified copy", reference_date=ref)
        assert res_copy.resolved_date == "2024-02-26"
        assert res_copy.anchor_type == "receipt_of_copy"
        assert res_copy.is_ambiguous is True
        assert res_copy.note and "receipt" in res_copy.note.lower()

        res_copy_no_ref = resolve_deadline("8 weeks from receipt of certified copy", reference_date=None)
        assert res_copy_no_ref.resolved_date is None
        assert res_copy_no_ref.anchor_type == "receipt_of_copy"
        assert res_copy_no_ref.is_ambiguous is True

        res_hearing = resolve_deadline("prior to the next listing")
        assert res_hearing.resolved_date is None
        assert res_hearing.anchor_type == "next_hearing"
        assert res_hearing.is_ambiguous is True

        assert resolve_deadline("before the next date of hearing").anchor_type == "next_hearing"
        assert resolve_deadline("next date of hearing").anchor_type == "next_hearing"

        res_event = resolve_deadline("as expeditiously as possible")
        assert res_event.resolved_date is None
        assert res_event.anchor_type == "event_triggered"
        assert res_event.is_ambiguous is True
        assert resolve_deadline("at the earliest").anchor_type == "event_triggered"

        res_urgent = resolve_deadline("forthwith", reference_date=date(2025, 5, 1))
        assert res_urgent.resolved_date == "2025-05-08"
        assert res_urgent.anchor_type == "urgent_unspecified"
        assert res_urgent.is_ambiguous is True

        res_unparsed = resolve_deadline("after final cabinet approval")
        assert res_unparsed.resolved_date is None
        assert res_unparsed.anchor_type == "unparsed"
        assert res_unparsed.is_ambiguous is True

        res_none = resolve_deadline(None)
        assert res_none.resolved_date is None
        assert res_none.anchor_type == "none"
        assert res_none.is_ambiguous is False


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

    def test_multi_entity_protects_canonical_names_and_preserves_unknowns(self):
        entities, amb = resolve_entities("Ministry of Environment, Forest and Climate Change and CPCB")
        assert entities == [
            "Ministry of Environment, Forest and Climate Change",
            "Central Pollution Control Board",
        ]
        assert amb is False

        entities_hw, amb_hw = resolve_entities("Department of Health & Family Welfare; BWSSB")
        assert entities_hw == [
            "Department of Health & Family Welfare",
            "Bangalore Water Supply & Sewerage Board",
        ]
        assert amb_hw is False

        entities_prot, amb_prot = resolve_entities("Health & Family Welfare; Roads and Buildings; PWD")
        assert entities_prot == [
            "Health & Family Welfare",
            "Roads and Buildings",
            "Public Works Department",
        ]
        assert amb_prot is True

        entities_mix, amb_mix = resolve_entities("State of Maharashtra, PWD and BMC")
        assert entities_mix == [
            "State of Maharashtra",
            "Public Works Department",
            "Brihanmumbai Municipal Corporation",
        ]
        assert amb_mix is True
        assert resolve_entity("State of Maharashtra, PWD and BMC") == (
            "State of Maharashtra, Public Works Department, Brihanmumbai Municipal Corporation",
            True,
        )

    def test_jurisdiction_qualifiers_and_repeated_leading_noise(self):
        assert resolve_entities("District Collector, Vellore") == (
            ["Office of the District Collector, Vellore"],
            False,
        )
        assert resolve_entities("Tamil Nadu Pollution Control Board") == (
            ["Tamil Nadu Pollution Control Board"],
            False,
        )
        assert resolve_entities("Learned Counsel for Respondent No. 2, BBMP") == (
            ["Bruhat Bengaluru Mahanagara Palike"],
            False,
        )
        assert resolve_entities("The Office of the BBMP") == (
            ["Bruhat Bengaluru Mahanagara Palike"],
            False,
        )
        assert resolve_entities("CPCB / MoEFCC") == (
            ["Central Pollution Control Board", "Ministry of Environment, Forest and Climate Change"],
            False,
        )
        assert resolve_entities("CPCB MoEFCC") == (
            ["Central Pollution Control Board", "Ministry of Environment, Forest and Climate Change"],
            False,
        )
        assert resolve_entities("State of Maharashtra Pollution Control Board") == (
            ["Maharashtra Pollution Control Board"],
            False,
        )
        assert resolve_entities("State of Karnataka Police") == (
            ["Karnataka State Police Department"],
            False,
        )
        assert resolve_entities("") == ([], True)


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

    def test_completeness_flags_missing_page_and_short_quote(self):
        d = {
            "directive_text": "File compliance affidavit.",
            "confidence": {"overall": 0.9},
            "source_page": None,
            "source_quote": "Too short",
            "ambiguity_flag": False,
            "ambiguity_reason": None,
        }
        flagged = validate_and_flag(d, page_count=5, require_quote=True)
        assert flagged["ambiguity_flag"] is True
        assert "missing" in flagged["ambiguity_reason"].lower()
        assert "quote" in flagged["ambiguity_reason"].lower()


class TestNormalizationService:
    def test_preserves_out_of_range_page_and_flags_completeness_and_duplicates(self):
        raw = {
            "case_id": "WP-777-2026",
            "court": "Madras High Court",
            "date_of_order": "01.02.2024",
            "page_count": 5,
            "directives": [
                {
                    "directive_text": "Submit status report on desilting.",
                    "responsible_entities": ["MoEFCC", "CPCB"],
                    "directive_kind": "interim",
                    "deadline_raw": "after monsoon",
                    "source_page": 99,
                    "source_quote": "short",
                    "confidence": {"overall": 0.9},
                },
                {
                    "directive_text": "Submit status report on desilting.",
                    "responsible_entity": "BBMP",
                    "deadline_raw": "within 4 weeks",
                    "source_page": 2,
                    "source_quote": "BBMP shall submit status report on desilting within four weeks.",
                    "confidence": {"overall": 0.92},
                },
            ],
        }
        normalized = normalize_extraction(raw)
        d0, d1 = normalized["directives"]

        assert d0["source_page"] == 99
        assert d0["ambiguity_flag"] is True
        assert d0["deadline_resolved"] is None
        assert d0["deadline_anchor"] == "unparsed"
        assert d0["directive_kind"] == "interim"
        assert d0["responsible_entities"] == [
            "Ministry of Environment, Forest and Climate Change",
            "Central Pollution Control Board",
        ]
        assert d0["responsible_entity"] == (
            "Ministry of Environment, Forest and Climate Change, Central Pollution Control Board"
        )
        assert "1-5" in d0["ambiguity_reason"]
        assert "quote" in d0["ambiguity_reason"].lower()

        assert d1["directive_kind"] == "operative"
        assert d1["deadline_resolved"] == "2024-02-29"
        assert d1["deadline_anchor"] == "order_date"
        assert d1["ambiguity_flag"] is True
        assert "duplicate" in d1["ambiguity_reason"].lower()
