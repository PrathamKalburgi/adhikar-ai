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
        assert directives[0]["ambiguity_flag"] is True
        assert directives[0]["ambiguity_reason"]

    def test_rejects_negation_flip(self):
        pages = [
            "The authority shall NOT submit the compliance report before the court within eight weeks.",
        ]
        directives = [
            {
                "directive_text": "Submit compliance report within four weeks.",
                "source_page": 1,
                "source_quote": "shall submit the compliance report before the court within four weeks",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            }
        ]
        stats = ground_directives_against_pdf(directives, pages_text=pages, extraction_mode="text")
        assert stats.ungrounded == 1
        assert stats.verified == 0
        assert directives[0]["grounding_status"] == "ungrounded"
        assert directives[0]["ambiguity_flag"] is True

    def test_rejects_amount_and_number_conflict(self):
        pages = [
            "Pay Rs. 5000 to DC on 12/06/2025 for O.A. 41/23 without fail.",
        ]
        directives = [
            {
                "directive_text": "Pay Rs. 500 to DC.",
                "source_page": 1,
                "source_quote": "Pay Rs. 500 to DC on 12/06/2025 for O.A. 41/23",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            }
        ]
        stats = ground_directives_against_pdf(directives, pages_text=pages, extraction_mode="text")
        assert stats.ungrounded == 1
        assert stats.verified == 0
        assert directives[0]["grounding_status"] == "ungrounded"
        assert directives[0]["ambiguity_flag"] is True

    def test_matches_hyphenation_and_ligatures(self):
        pages = [
            "The respondent shall ﬁle a detailed compli-\nance report along with geo-tagged photos.",
        ]
        directives = [
            {
                "directive_text": "File a detailed compliance report.",
                "source_page": 1,
                "source_quote": "shall file a detailed compliance report",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            }
        ]
        stats = ground_directives_against_pdf(directives, pages_text=pages, extraction_mode="text")
        assert stats.verified == 1
        assert directives[0]["grounding_status"] == "verified"
        assert directives[0]["source_page"] == 1

    def test_matches_cross_page_quote(self):
        pages = [
            "Introductory recitals of the writ petition.",
            "Preliminary objections raised by counsel.",
            "Preamble. The Municipal Commissioner shall ensure complete remediation of",
            "the polluted lake bed and submit a status report within six weeks.",
        ]
        quote = (
            "The Municipal Commissioner shall ensure complete remediation of "
            "the polluted lake bed and submit a status report within six weeks"
        )
        d_verified = [
            {
                "directive_text": "Remediate lake bed.",
                "source_page": 3,
                "source_quote": quote,
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            }
        ]
        stats_v = ground_directives_against_pdf(d_verified, pages_text=pages, extraction_mode="text")
        assert stats_v.verified == 1
        assert d_verified[0]["grounding_status"] == "verified"
        assert d_verified[0]["source_page"] == 3

        d_relocated = [
            {
                "directive_text": "Remediate lake bed.",
                "source_page": 1,
                "source_quote": quote,
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            }
        ]
        stats_r = ground_directives_against_pdf(d_relocated, pages_text=pages, extraction_mode="text")
        assert stats_r.relocated == 1
        assert d_relocated[0]["grounding_status"] == "relocated"
        assert d_relocated[0]["source_page"] == 3

    def test_duplicate_quote_prefers_last_operative_page(self):
        quote = "BBMP shall clear all encroachments along the rajakaluve within 30 days"
        pages = ["Filler page text."] * 75
        pages[3] = f"Recital of earlier interim order: {quote}."
        pages[73] = f"Operative direction: {quote} and file compliance affidavit."
        directives = [
            {
                "directive_text": "Clear rajakaluve encroachments.",
                "source_page": 1,
                "source_quote": quote,
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            }
        ]
        stats = ground_directives_against_pdf(directives, pages_text=pages, extraction_mode="text")
        assert stats.relocated == 1
        assert directives[0]["grounding_status"] == "relocated"
        assert directives[0]["source_page"] == 74

    def test_missing_source_quote_never_falls_back_to_directive_text(self):
        pages = [
            "The District Collector shall inspect the industrial unit within 15 days.",
        ]
        directives = [
            {
                "directive_text": "The District Collector shall inspect the industrial unit within 15 days.",
                "source_page": 1,
                "source_quote": None,
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            },
            {
                "directive_text": "The District Collector shall inspect the industrial unit within 15 days.",
                "source_page": 1,
                "source_quote": "",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            },
        ]
        stats = ground_directives_against_pdf(directives, pages_text=pages, extraction_mode="text")
        assert stats.ungrounded == 2
        assert stats.verified == 0
        for d in directives:
            assert d["grounding_status"] == "ungrounded"
            assert d["ambiguity_flag"] is True
            assert d["ambiguity_reason"]

    def test_rejects_first_12_words_verbatim_with_hallucinated_tail(self):
        pages = [
            "The BBMP shall complete stormwater drain desilting within four weeks from the date of this order.",
        ]
        directives = [
            {
                "directive_text": "Desilt drains within 24 hours and deposit Rs. 99999.",
                "source_page": 1,
                "source_quote": (
                    "The BBMP shall complete stormwater drain desilting within four weeks "
                    "within 24 hours by depositing Rs. 99999"
                ),
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            }
        ]
        stats = ground_directives_against_pdf(directives, pages_text=pages, extraction_mode="text")
        assert stats.ungrounded == 1
        assert stats.verified == 0
        assert directives[0]["grounding_status"] == "ungrounded"
        assert directives[0]["ambiguity_flag"] is True

    def test_order_no_does_not_trigger_false_negation(self):
        pages = [
            "Respondent No. 2 KSPCB shall inspect the site under Order No. 14 within ten days.",
        ]
        directives = [
            {
                "directive_text": "Inspect site under Order No. 14.",
                "source_page": 1,
                "source_quote": "Respondent No. 2 KSPCB shall inspect the site under Order No. 14 within ten days",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            }
        ]
        stats = ground_directives_against_pdf(directives, pages_text=pages, extraction_mode="text")
        assert stats.verified == 1
        assert directives[0]["grounding_status"] == "verified"

    def test_respects_page_numbers_mapping_for_truncated_pdfs(self):
        pages = [
            "Head page one content.",
            "Head page two ends with: The municipal board shall immediately install",
            "continuous ambient air quality monitoring stations.",
            "Tail page three hundred operative order: DC shall seal illegal borewells within 48 hours.",
        ]
        page_numbers = [1, 2, 299, 300]
        directives = [
            {
                "directive_text": "Seal illegal borewells within 48 hours.",
                "source_page": 1,
                "source_quote": "DC shall seal illegal borewells within 48 hours",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            },
            {
                # Spans truncated gap between page 2 and page 299 - must NOT stitch!
                "directive_text": "Install air monitoring stations.",
                "source_page": 2,
                "source_quote": "The municipal board shall immediately install continuous ambient air quality monitoring stations",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            },
        ]
        stats = ground_directives_against_pdf(
            directives,
            pages_text=pages,
            extraction_mode="text",
            page_numbers=page_numbers,
        )
        assert stats.relocated == 1
        assert directives[0]["grounding_status"] == "relocated"
        assert directives[0]["source_page"] == 300
        assert stats.ungrounded == 1
        assert directives[1]["grounding_status"] == "ungrounded"

    def test_rejects_boundary_leading_negation_fuzzy_and_exact(self):
        pages = [
            "Whereas the petitioner appeared. No coercive steps shall be taken against the petitioner until further orders by this court.",
        ]
        directives = [
            {
                "directive_text": "Take all coercive steps against petitioner.",
                "source_page": 1,
                "source_quote": "All coercive steps shall be taken against the petitioner until further orders",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            },
            {
                "directive_text": "Take coercive steps against petitioner.",
                "source_page": 1,
                "source_quote": "coercive steps shall be taken against the petitioner until further orders",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            },
        ]
        stats = ground_directives_against_pdf(directives, pages_text=pages, extraction_mode="text")
        assert stats.ungrounded == 2
        assert stats.verified == 0
        for d in directives:
            assert d["grounding_status"] == "ungrounded"
            assert d["ambiguity_flag"] is True

    def test_rejects_boundary_trailing_condition_fuzzy_and_exact(self):
        pages = [
            "The authority shall submit the compliance report before the court unless stayed by the Division Bench.",
        ]
        directives = [
            {
                "directive_text": "Submit compliance report forthwith.",
                "source_page": 1,
                "source_quote": "The authority shall submit the compliance report before the court forthwith",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            },
            {
                "directive_text": "Submit compliance report.",
                "source_page": 1,
                "source_quote": "The authority shall submit the compliance report before the court",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            },
        ]
        stats = ground_directives_against_pdf(directives, pages_text=pages, extraction_mode="text")
        assert stats.ungrounded == 2
        assert stats.verified == 0
        for d in directives:
            assert d["grounding_status"] == "ungrounded"
            assert d["ambiguity_flag"] is True

    def test_preceding_sentence_negation_does_not_falsely_reject_valid_quote(self):
        pages = [
            "The stay is not granted. The authority shall submit the compliance report within four weeks.",
        ]
        directives = [
            {
                "directive_text": "Submit compliance report within four weeks.",
                "source_page": 1,
                "source_quote": "The authority shall submit the compliance report within four weeks.",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            }
        ]
        stats = ground_directives_against_pdf(directives, pages_text=pages, extraction_mode="text")
        assert stats.verified == 1
        assert directives[0]["grounding_status"] == "verified"
        assert directives[0]["ambiguity_flag"] is False

    def test_fuzzy_grounding_76_pages_shared_vocabulary_fast_and_accurate(self):
        import time

        shared_vocab = (
            "The municipal commissioner shall complete desilting northern feeder canal six weeks "
            "compliance report inspection lake stormwater drain remediation committee proceedings "
            "affidavit submission hearing respondent petitioner monitoring station industrial unit "
            "environmental clearance buffer zone boundary authority district collector action plan "
        )
        # 76 pages of ~360 words each sharing ALL quote vocabulary scattered across every page
        filler_words = shared_vocab.split()
        # Shuffle/interleave words on filler pages so every token exists on every page without forming the quote
        interleaved = " ".join(filler_words[::2] + filler_words[1::2])
        filler_page = " ".join([interleaved] * 10)
        pages = [filler_page for _ in range(76)]
        pages[19] = (
            f"{' '.join([interleaved] * 5)} "
            "The municipal commissioner shall complete desilting of the northern feeder canal within six weeks. "
            f"{' '.join([interleaved] * 5)}"
        )
        directives = [
            {
                "directive_text": "Complete desilting of northern feeder canal within six weeks.",
                "source_page": 1,
                "source_quote": "The municipal commissioner must complete desilting of the northern feeder canal within six weeks",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            }
        ]
        t0 = time.perf_counter()
        stats = ground_directives_against_pdf(directives, pages_text=pages, extraction_mode="text")
        elapsed = time.perf_counter() - t0
        assert stats.relocated == 1
        assert directives[0]["grounding_status"] == "relocated"
        assert directives[0]["source_page"] == 20
        assert elapsed < 0.5

    def test_skips_hybrid_vision_page_with_empty_or_sparse_text_layer(self):
        long_text_p1 = (
            "IN THE HIGH COURT OF KARNATAKA AT BENGALURU. "
            "Preliminary recitals and detailed factual submissions regarding municipal stormwater "
            "drainage maintenance across all administrative zones of Bengaluru. "
            "The BBMP shall complete stormwater drain desilting within four weeks from today."
        )
        long_text_p3 = (
            "FINAL DIGITAL ORDER PAGE THREE. "
            "After hearing learned counsel for both parties and perusing the detailed status report, "
            "affidavits, field inspection records, and technical compliance annexures placed on record "
            "before this Honourable Court in the present writ petition, "
            "the KSPCB shall submit an ambient air quality monitoring report forthwith before this Court."
        )
        assert len("".join(long_text_p3.split())) >= 250
        pages = [
            long_text_p1,
            "",  # scanned image-only page (empty text layer)
            long_text_p3,
        ]
        directives = [
            {
                "directive_text": "Desilt stormwater drains.",
                "source_page": 1,
                "source_quote": "The BBMP shall complete stormwater drain desilting within four weeks",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            },
            {
                "directive_text": "Restore lake embankment per scanned order.",
                "source_page": 2,
                "source_quote": "Restore the breached lake embankment and submit geo-tagged compliance photographs",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            },
            {
                "directive_text": "Submit air quality monitoring report.",
                "source_page": 3,
                "source_quote": "the KSPCB shall submit an ambient air quality monitoring report forthwith",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            },
        ]
        stats = ground_directives_against_pdf(
            directives,
            pages_text=pages,
            extraction_mode="hybrid",
            vision_pages={2, 3},
        )
        assert stats.verified == 2
        assert stats.skipped == 1
        assert stats.ungrounded == 0
        assert directives[0]["grounding_status"] == "verified"
        assert directives[1]["grounding_status"] == "skipped"
        assert directives[1]["ambiguity_flag"] is True
        assert "vision" in directives[1]["grounding_note"].lower()
        assert "not found" not in directives[1]["grounding_note"].lower()
        assert directives[2]["grounding_status"] == "verified"

        # Sparse stamp-only text layer (<250 non-whitespace chars) on a vision page also skips
        sparse_pages = [long_text_p1, "COURT STAMP ORDER COPY PAGE 2"]
        sparse_directives = [
            {
                "directive_text": "Remove encroachment from scanned annexure.",
                "source_page": 2,
                "source_quote": "Remove unauthorized commercial shed constructed on survey number forty five",
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            }
        ]
        sparse_stats = ground_directives_against_pdf(
            sparse_directives,
            pages_text=sparse_pages,
            extraction_mode="hybrid",
            vision_pages=[2],
        )
        assert sparse_stats.skipped == 1
        assert sparse_stats.ungrounded == 0
        assert sparse_directives[0]["grounding_status"] == "skipped"

    def test_fuzzy_grounding_rejects_single_digit_deadline_mismatch(self):
        pages = [
            "The Bruhat Bengaluru Mahanagara Palike shall complete stormwater drain desilting "
            "and file a compliance report before this court within 8 weeks from today.",
        ]
        directives = [
            {
                "directive_text": "Complete stormwater drain desilting within 4 weeks.",
                "source_page": 1,
                "source_quote": (
                    "The Bruhat Bengaluru Mahanagara Palike shall complete stormwater drain desilting "
                    "and file a compliance report before this court within 4 weeks from today."
                ),
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            }
        ]
        stats = ground_directives_against_pdf(directives, pages_text=pages, extraction_mode="text")
        assert stats.ungrounded == 1
        assert stats.verified == 0
        assert directives[0]["grounding_status"] == "ungrounded"
        assert "numeric" in directives[0]["grounding_note"].lower()

    def test_fuzzy_grounding_guards_unit_single_digits_without_false_rejections(self):
        unit_cases = [
            ("days", "5", "9"),
            ("day", "1", "3"),
            ("week", "1", "4"),
            ("months", "2", "6"),
            ("month", "1", "3"),
            ("years", "2", "5"),
            ("year", "1", "4"),
            ("hours", "4", "8"),
            ("hour", "1", "6"),
            ("no", "2", "7"),
            ("crore", "5", "9"),
            ("lakh", "3", "7"),
            ("lakhs", "2", "8"),
            ("percent", "5", "9"),
        ]
        for unit, actual_num, wrong_num in unit_cases:
            pages = [
                f"The competent municipal authority shall complete full compliance verification "
                f"and pay or execute {actual_num} {unit} as directed by this Honble Court.",
            ]
            directives = [
                {
                    "directive_text": f"Comply with {wrong_num} {unit}.",
                    "source_page": 1,
                    "source_quote": (
                        f"The competent municipal authority shall complete full compliance verification "
                        f"and pay or execute {wrong_num} {unit} as directed by this Honble Court."
                    ),
                    "ambiguity_flag": False,
                    "ambiguity_reason": None,
                }
            ]
            stats = ground_directives_against_pdf(directives, pages_text=pages, extraction_mode="text")
            assert stats.ungrounded == 1, f"Expected mismatch rejection for {actual_num} vs {wrong_num} {unit}"
            assert directives[0]["grounding_status"] == "ungrounded"

        # Non-unit single digit (paragraph index) must not cause spurious numeric mismatch
        pages_para = [
            "Paragraph 1. The BBMP shall complete stormwater drain desilting and submit an affidavit within four weeks.",
        ]
        directives_para = [
            {
                "directive_text": "Desilt drains and submit affidavit.",
                "source_page": 1,
                "source_quote": (
                    "Paragraph 2. The BBMP shall complete stormwater drain desilting and submit an affidavit within four weeks."
                ),
                "ambiguity_flag": False,
                "ambiguity_reason": None,
            }
        ]
        stats_para = ground_directives_against_pdf(
            directives_para, pages_text=pages_para, extraction_mode="text"
        )
        assert stats_para.verified == 1
        assert directives_para[0]["grounding_status"] == "verified"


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
