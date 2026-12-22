from __future__ import annotations

from google.genai import types

from services.extraction_service import resolve_thinking_level
from services.grounding_service import ground_directives_against_pdf


class TestGroundingVerifier:
    def test_verifies_verbatim_quote_on_claimed_page(self):
        pages = [
            "Preliminary facts and background submissions by the petitioner.",
            "The BBMP shall complete stormwater drain desilting within four weeks from today.",
        ]
        directives = [
            {
                "directive_text": "Desilt stormwater drains within four weeks.",
                "source_page": 2,
                "source_quote": "BBMP shall complete stormwater drain desilting within four weeks",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            }
        ]
        stats = ground_directives_against_pdf(directives, pages_text=pages, extraction_mode="text")
        assert stats.verified == 1
        assert directives[0]["grounding_status"] == "verified"
        assert directives[0]["source_page"] == 2
        assert directives[0]["ambiguity_flag"] is False

    def test_auto_corrects_wrong_source_page(self):
        pages = [
            "Header page with party names and advocates.",
            "Arguments heard on interim application.",
            "Respondent No. 2 KSPCB shall submit an ambient air quality monitoring report forthwith.",
        ]
        directives = [
            {
                "directive_text": "Submit air quality monitoring report.",
                "source_page": 1,
                "source_quote": "KSPCB shall submit an ambient air quality monitoring report forthwith",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            }
        ]
        stats = ground_directives_against_pdf(directives, pages_text=pages, extraction_mode="text")
        assert stats.relocated == 1
        assert directives[0]["grounding_status"] == "relocated"
        assert directives[0]["source_page"] == 3

    def test_flags_ungrounded_quote_as_ambiguous(self):
        pages = [
            "The writ petition is dismissed as withdrawn with no order as to costs.",
        ]
        directives = [
            {
                "directive_text": "Construct a 500-bed hospital in Mysuru within 30 days.",
                "source_page": 1,
                "source_quote": "construct a 500 bed hospital in Mysuru within 30 days",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            }
        ]
        stats = ground_directives_against_pdf(directives, pages_text=pages, extraction_mode="text")
        assert stats.ungrounded == 1
        assert directives[0]["grounding_status"] == "ungrounded"
        assert directives[0]["ambiguity_flag"] is True
        assert "grounded" in directives[0]["ambiguity_reason"].lower()

    def test_skips_grounding_for_scanned_native_pdf(self):
        directives = [
            {
                "directive_text": "Inspect lake boundary.",
                "source_page": 2,
                "source_quote": "inspect lake boundary",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            }
        ]
        stats = ground_directives_against_pdf(directives, pages_text=[""], extraction_mode="native_pdf")
        assert stats.skipped == 1
        assert directives[0]["grounding_status"] == "skipped"


def test_resolve_thinking_level_model_aware():
    # gemini-helium supports full MINIMAL..XHIGH
    assert resolve_thinking_level("minimal", "gemini-helium") == types.ThinkingLevel.MINIMAL
    assert resolve_thinking_level("xhigh", "gemini-helium") == types.ThinkingLevel.XHIGH
    # gemini-4-hydrogen clamps MINIMAL -> LOW, allows XHIGH
    assert resolve_thinking_level("minimal", "gemini-4-hydrogen") == types.ThinkingLevel.LOW
    assert resolve_thinking_level("xhigh", "gemini-4-hydrogen") == types.ThinkingLevel.XHIGH
    # gemini-3.8-flash clamps MINIMAL -> LOW and XHIGH -> HIGH
    assert resolve_thinking_level("minimal", "gemini-3.8-flash") == types.ThinkingLevel.LOW
    assert resolve_thinking_level("xhigh", "gemini-3.8-flash") == types.ThinkingLevel.HIGH
    # gemini-3.5-flash-lite allows MINIMAL, clamps XHIGH -> HIGH
    assert resolve_thinking_level("minimal", "gemini-3.5-flash-lite") == types.ThinkingLevel.MINIMAL
    assert resolve_thinking_level("xhigh", "gemini-3.5-flash-lite") == types.ThinkingLevel.HIGH
    assert resolve_thinking_level("Medium", "gemini-helium") == types.ThinkingLevel.MEDIUM
    assert resolve_thinking_level("unknown", "gemini-helium") == types.ThinkingLevel.LOW
