"""Conservative, local query expansion for short contextual messages."""
import re


def rewrite_query(message, previous_messages):
    original = str(message or "").strip()
    words = original.split()
    contextual = bool(re.search(r"(?i)\b(it|that|this|there|when|where|what time|kitne|kab|kahan)\b", original))
    if not original or re.fullmatch(r"(?i)(hi|hello|thanks|ok|bye)[!. ]*", original):
        return original
    if len(words) >= 6 and not contextual and not re.search("\u0915\u092c|\u0915\u0939|\u0915\u093f\u0924|\u0935\u0939", original):
        return original
    previous = [str(item.get("content") or "").strip() for item in previous_messages[-3:]
                if str(item.get("content") or "").strip()]
    if not previous:
        return original
    hint = " ".join(previous)[-500:]
    return f"{original} Context: {hint}"
