"""Entity preservation for the isolated IndicTrans2 process."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter

MODEL_REVISION = "d66a2122ad6d28184f3dc3797b652bd80ae3f65f"
_CLOCK = re.compile(r"(?<!\d)(\d{1,2})\s*:\s*(\d{2})(?!\d)")
_ALL_NUMBERS = re.compile(r"(?<!\d)\d+(?:[.,/]\d+)*(?!\d)")
_MONTH = re.compile(
    r"(?i)(january|february|march|april|may|june|july|august|september|october|november|december|"
    r"\u091c\u0928\u0935\u0930\u0940|\u092b\u0930\u0935\u0930\u0940|\u092e\u093e\u0930\u094d\u091a|"
    r"\u0905\u092a\u094d\u0930\u0948\u0932|\u092e\u0908|\u091c\u0942\u0928|\u091c\u0941\u0932\u093e\u0908|"
    r"\u0905\u0917\u0938\u094d\u0924|\u0938\u093f\u0924\u0902\u092c\u0930|\u0905\u0915\u094d\u091f\u0942\u092c\u0930|"
    r"\u0928\u0935\u0902\u092c\u0930|\u0926\u093f\u0938\u0902\u092c\u0930)"
)
_NEGATION = re.compile(r"(?i)\b(?:no|not|never|cannot|can't|don't|didn't|won't|neither|nor)\b|\u0928\u0939\u0940\u0902|\u0928\u093e\u0939\u0940|\u092e\u0924|\u0928\u0915\u094b")
_TEMPORAL_DAY = re.compile(r"(?i)\b(?:today|tomorrow|yesterday|tonight|next day)\b|\u0906\u091c|\u0909\u0926\u094d\u092f\u093e|\u0915\u0932")


def ascii_digits(text: str) -> str:
    return "".join(str(unicodedata.digit(c)) if c.isdigit() else c for c in text)


def mask_clocks(text: str) -> dict:
    normalized = ascii_digits(text)
    matches = list(_CLOCK.finditer(normalized))
    masked = normalized
    markers = []
    for i, match in reversed(list(enumerate(matches))):
        # The toolkit/model experiment preserved the punctuated long numeric
        # form reliably via its own <IDn> wrapper; a bare long integer vanished.
        marker = f"9911:{1001 + i:04d}"
        markers.append({"marker": marker, "value": match.group(0).replace(" ", "")})
        masked = masked[:match.start()] + marker + masked[match.end():]
    markers.reverse()
    return {"source": text, "normalized_source": normalized, "masked": masked, "markers": markers}


def _entity_values(text: str) -> list[str]:
    return [m.group(0).replace(" ", "") for m in _ALL_NUMBERS.finditer(ascii_digits(text))]


def _has_temporal_qualifier(text: str) -> bool:
    return bool(_TEMPORAL_DAY.search(text))


def restore_and_validate(source: str, translated: str, protected: dict) -> dict:
    out = ascii_digits(translated)
    markers = protected["markers"]
    if any(out.count(m["marker"]) != 1 for m in markers):
        return {"status": "REJECTED", "reason": "ENTITY_MARKER_MISSING_OR_DUPLICATED"}
    locations = [out.index(m["marker"]) for m in markers]
    if locations != sorted(locations):
        return {"status": "REJECTED", "reason": "ENTITY_MARKER_ORDER_CHANGED"}
    restored = out
    for item in markers:
        restored = restored.replace(item["marker"], item["value"], 1)

    # Clock spans are validated through one-to-one ordered markers above. Compare
    # the remaining numerical entities separately so English can reorder an
    # intact phrase such as "room 204 at 5:30" without losing alignment.
    source_nonclock = _CLOCK.sub(" ", ascii_digits(source))
    output_nonclock = _CLOCK.sub(" ", restored)
    source_values = _entity_values(source_nonclock)
    output_values = _entity_values(output_nonclock)
    if Counter(source_values) != Counter(output_values):
        return {"status": "REJECTED", "reason": "NUMERIC_ENTITY_SET_CHANGED"}
    if len(source_values) > 1 and source_values != output_values:
        # Equal multisets with changed order are not restored speculatively.
        return {"status": "REJECTED", "reason": "NUMERIC_ENTITY_ORDER_CHANGED"}
    source_neg = bool(_NEGATION.search(source))
    output_neg = bool(re.search(r"(?i)\b(?:no|not|never|cannot|can't|don't|didn't|won't|neither|nor)\b", restored))
    if source_neg and not output_neg:
        return {"status": "REJECTED", "reason": "NEGATION_NOT_PRESERVED"}
    if _has_temporal_qualifier(source) and not _has_temporal_qualifier(restored):
        return {"status": "REJECTED", "reason": "TEMPORAL_QUALIFIER_MISSING"}
    uncertain = []
    if "\u0915\u0932" in source:
        uncertain.append("hindi_kal_temporal_direction_ambiguous")
    sidecar = [{"kind": "clock", "source_value": item["value"], "marker": item["marker"],
                "verified": True} for item in markers]
    sidecar.extend({"kind": "numeric", "source_value": value, "verified": True}
                   for value in source_values if value not in [m["value"] for m in markers])
    return {"status": "TRANSLATED", "normalized_text": restored, "entity_sidecar": sidecar,
            "uncertainty_indicators": uncertain,
            "semantic_validation": {"numeric_values_preserved": True,
                                    "negation_preserved": not source_neg or output_neg,
                                    "temporal_qualifier_present": not _has_temporal_qualifier(source) or _has_temporal_qualifier(restored)}}
