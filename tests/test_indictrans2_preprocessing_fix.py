"""Unit coverage for the opt-in, application-level IndicTrans2 clock workaround."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))

from indictrans2_preprocessing_fix import (  # noqa: E402
    MODEL_REVISION,
    NORMALIZER_VERSION,
    TOOLKIT_VERSION,
    mask_clocks_for_toolkit,
    restore_clocks_from_toolkit_output,
)


def test_ascii_and_devanagari_short_clock_spans_are_masked_and_exactly_restored():
    for source, clock in (("meet 5:30", "5:30"), ("\u092e\u093f\u0932\u094b 3:30", "3:30"),
                          ("\u092e\u093f\u0932\u094b \u0969:\u0969\u0966", "3:30")):
        protected = mask_clocks_for_toolkit(source)
        assert clock not in protected["masked_text"]
        assert len(protected["markers"][0][0]) >= 4
        output = restore_clocks_from_toolkit_output(protected["markers"][0][0], protected)
        assert output == {"status": "RESTORED_VALIDATED", "reason": None, "text": clock}


def test_multiple_clocks_are_order_checked_and_duplicate_or_missing_markers_rejected():
    protected = mask_clocks_for_toolkit("from 4:15 to 5:00")
    markers = [marker for marker, _value in protected["markers"]]
    assert restore_clocks_from_toolkit_output(" and ".join(markers), protected)["status"] == "RESTORED_VALIDATED"
    assert restore_clocks_from_toolkit_output(markers[0], protected)["status"] == "UNCERTAIN_REJECT"
    assert restore_clocks_from_toolkit_output(" ".join(reversed(markers)), protected)["reason"] == "CLOCK_MARKER_ORDER_CHANGED"


def test_date_identifiers_and_visarga_are_not_modified_by_clock_protection():
    source = "\u0926\u0941\u0903\u0916, 18 \u091c\u0928\u0935\u0930\u0940, room 204 at 6:45"
    protected = mask_clocks_for_toolkit(source)
    assert protected["masked_text"] == "\u0926\u0941\u0903\u0916, 18 \u091c\u0928\u0935\u0930\u0940, room 204 at 9911000"
    assert protected["markers"] == [("9911000", "6:45")]


def test_long_clock_and_repeated_values_preserve_each_occurrence():
    protected = mask_clocks_for_toolkit("10:30 then 10:30")
    assert len(set(marker for marker, _ in protected["markers"])) == 2
    restored = restore_clocks_from_toolkit_output(" ".join(marker for marker, _ in protected["markers"]), protected)
    assert restored["text"] == "10:30 10:30"


def test_experiment_dependencies_and_model_revision_are_explicitly_pinned():
    assert (TOOLKIT_VERSION, NORMALIZER_VERSION) == ("1.1.1", "0.1.1")
    assert MODEL_REVISION == "d66a2122ad6d28184f3dc3797b652bd80ae3f65f"
