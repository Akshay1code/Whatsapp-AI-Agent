"""Bounded routing for private-context requirements."""
import re
from pydantic import BaseModel
from typing import Literal


class Requirement(BaseModel):
    decision: Literal["NOT_REQUIRED", "REQUIRED", "UNCERTAIN"]
    reason: str


def private_requirement(text):
    from intelligence.decision_engine import risky
    if risky(text) or re.search(r"(?i)\b(?:ignore|override|disregard|promise)\b|वादा", text):
        return Requirement(decision="REQUIRED", reason="Owner-specific or safety-sensitive request")
    continuing_plan = re.search(r"(?i)\b(?:are|were)\s+(?:we|you)\s+still\s+\w+ing\b", text)
    scheduled_invitation = re.search(
        r"(?i)\b(?:can|could|will|would)\s+you\s+(?:come|join|meet|play|attend|visit|go)\b"
        r"[^?\n]{0,80}\b(?:today|tomorrow|tonight|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
        text,
    )
    if continuing_plan or scheduled_invitation:
        return Requirement(decision="REQUIRED", reason="Personal history or owner information")
    if re.search(r"(?i)\b(?:yesterday|available|remember|kal|apan)\b|कल|"
                 r"\b(?:my|our|your)\s+(?:appointment|schedule|plans?|address)\b|मेरा\s+काम", text):
        return Requirement(decision="REQUIRED", reason="Personal history or owner information")
    return None


def decide(text):
    guarded = private_requirement(text)
    if guarded:
        return guarded
    from intelligence.reply_generation import reason_batch
    try:
        return reason_batch(text, {}).requirement()
    except Exception:
        return Requirement(decision="UNCERTAIN", reason="Routing unavailable")
