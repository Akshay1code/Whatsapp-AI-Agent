"""Application-level clock protection for the pinned IndicTrans2 toolkit experiment.

IndicTransToolkit 1.1.1 / indic-nlp-library-itt 0.1.1 corrupts ASCII clock
values in Devanagari input. This module masks clocks as numeric IDs before the
toolkit normalizer, then restores only IDs that survive exactly once and in
order. It never edits installed third-party files. It is deliberately not wired
into application startup; callers must opt in and provide the pinned toolkit.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter

TOOLKIT_VERSION = "1.1.1"
NORMALIZER_VERSION = "0.1.1"
MODEL_ID = "ai4bharat/indictrans2-indic-en-dist-200M"
MODEL_REVISION = "d66a2122ad6d28184f3dc3797b652bd80ae3f65f"

_CLOCK = re.compile(r"(?<!\d)(\d{1,2})\s*:\s*(\d{2})(?!\d)")


def ascii_digits(text: str) -> str:
    """Normalize Unicode decimal digits without changing any other character."""
    return "".join(str(unicodedata.digit(char)) if char.isdigit() else char for char in text)


def mask_clocks_for_toolkit(text: str) -> dict:
    """Replace clock spans with unique long numeric IDs the toolkit protects.

    Four or more digits after punctuation removal trigger IndicTransToolkit's
    numeric placeholder path. Markers use seven digits and are verified after
    toolkit postprocessing; arbitrary textual sentinels are not assumed safe.
    """
    source = ascii_digits(text)
    clocks = list(_CLOCK.finditer(source))
    masked = source
    markers = []
    for index, match in reversed(list(enumerate(clocks))):
        marker = f"991{index + 1000:04d}"
        markers.append((marker, match.group(0).replace(" ", "")))
        masked = masked[:match.start()] + marker + masked[match.end():]
    markers.reverse()
    return {"source": text, "digit_normalized_source": source, "masked_text": masked,
            "markers": markers}


def restore_clocks_from_toolkit_output(toolkit_output: str, protected: dict) -> dict:
    """Restore exact source clocks only after one-to-one ordered marker checks."""
    markers = protected["markers"]
    output = ascii_digits(toolkit_output)
    if any(output.count(marker) != 1 for marker, _value in markers):
        return {"status": "UNCERTAIN_REJECT", "reason": "CLOCK_MARKER_MISSING_OR_DUPLICATED",
                "text": None}
    positions = [output.index(marker) for marker, _value in markers]
    if positions != sorted(positions):
        return {"status": "UNCERTAIN_REJECT", "reason": "CLOCK_MARKER_ORDER_CHANGED",
                "text": None}
    restored = output
    for marker, original_value in markers:
        restored = restored.replace(marker, original_value, 1)
    # Every restored entity must still be represented exactly once.
    expected = Counter(value for _marker, value in markers)
    if any(restored.count(value) != count for value, count in expected.items()):
        return {"status": "UNCERTAIN_REJECT", "reason": "CLOCK_RESTORATION_VALIDATION_FAILED",
                "text": None}
    return {"status": "RESTORED_VALIDATED", "reason": None, "text": restored}


def preprocess_with_clock_protection(text: str, processor, *, source_language: str) -> dict:
    """Use the installed pinned processor without patching its implementation."""
    protected = mask_clocks_for_toolkit(text)
    preprocessed = processor.preprocess_batch([protected["masked_text"]],
        src_lang=source_language, tgt_lang="eng_Latn")[0]
    return {**protected, "preprocessed": preprocessed}


def postprocess_with_clock_protection(raw_translation: str, processor, protected: dict) -> dict:
    """Postprocess and validate protected entities against original source spans."""
    output = processor.postprocess_batch([raw_translation], lang="eng_Latn")[0]
    return restore_clocks_from_toolkit_output(output, protected)
