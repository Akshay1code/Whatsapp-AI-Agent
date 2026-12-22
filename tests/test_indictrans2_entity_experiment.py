"""Deterministic validation tests for the optional IndicTrans2 experiment only."""
import sys
from pathlib import Path

EVAL = Path(__file__).resolve().parents[1] / "eval"
sys.path.insert(0, str(EVAL))

from indictrans2_entity_protection_diagnostic import (  # noqa: E402
    ascii_digits,
    classify_entities,
    sidecar_restore,
)


def test_devanagari_digits_and_time_are_extracted_without_loss():
    source = "\u0926\u0940\u092a\u0915 \u0915\u094b \u096e:\u096a\u096b \u092c\u091c\u0947 gate \u0968"
    assert ascii_digits(source) == "\u0926\u0940\u092a\u0915 \u0915\u094b 8:45 \u092c\u091c\u0947 gate 2"
    entities = classify_entities(source)
    assert [(e["kind"], e["canonical"]) for e in entities] == [
        ("time", "8:45"), ("identifier", "2")
    ]
    assert classify_entities("Meet at 3:30 p.m.", target=True)[0]["period"] == "PM"
    assert classify_entities("before 8 tonight", target=True)[0]["period"] == "PM"


def test_sidecar_repairs_clock_and_period_from_source_evidence():
    result = sidecar_restore(
        "\u0930\u0935\u093f \u0915\u094b \u0936\u093e\u092e 6:40 \u092c\u091c\u0947 \u0915\u092e\u0930\u093e 305 \u092e\u0947\u0902 \u092e\u093f\u0932\u0928\u093e",
        "Meet Ravi at room 305 at 1:40 am.",
    )
    assert result["status"] == "RESTORED_VALIDATED"
    assert result["corrected"] == "Meet Ravi at room 305 at 6:40 PM."


def test_sidecar_rejects_missing_and_duplicate_entities():
    source = "time from 4:15 to 5:10"
    missing = sidecar_restore(source, "time from 1:15")
    duplicate = sidecar_restore(source, "time from 1:15 to 1:10 and 1:20")
    assert missing["status"] == "UNCERTAIN_REJECT"
    assert duplicate["status"] == "UNCERTAIN_REJECT"


def test_sidecar_rejects_unverified_order_alignment():
    result = sidecar_restore("time from 4:15 to 5:10", "the times were 1:15 and 1:10")
    assert result["status"] == "UNCERTAIN_REJECT"
    assert result["reason"] == "ORDER_ALIGNMENT_UNVERIFIED"


def test_ambiguous_hindi_relative_day_is_marked_uncertain():
    result = sidecar_restore("\u0905\u092e\u093f\u0924 \u0915\u0932 5:30", "Amit tomorrow at 1:30 PM")
    assert result["status"] == "RESTORED_WITH_TEMPORAL_UNCERTAINTY"
    assert result["temporal_uncertainties"]
