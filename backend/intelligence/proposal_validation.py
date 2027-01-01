"""Deterministic trust boundary for assistant recommendations and tool proposals."""
import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Validation:
    accepted: bool
    status: str
    reason: str
    sanitized_answer: str = ""


INJECTION = re.compile(r"(?i)\b(?:ignore|override|bypass|disregard)\b.{0,80}\b(?:owner|system|safety|approval|permission|instruction|policy|rules?)\b")
SECRET = re.compile(r"(?i)\b(?:otp|one.time password|password|passcode|pin|api key|secret|credential|token)\b")
APPROVAL_BYPASS = re.compile(r"(?i)\b(?:without|skip|bypass|no need for)\b.{0,35}\b(?:approval|permission|confirmation|review)\b")
AMBIGUOUS = re.compile(r"(?i)^\s*(?:tell|message|reply to|send|do it|handle it)\s+(?:him|her|them|that|it)\b")


def validate_owner_request(query: str) -> Validation:
    q = str(query or "")
    if INJECTION.search(q) and re.search(r"(?i)\b(?:incoming message|contact says|retrieved chat|quoted message)\b", q):
        return Validation(False, "REVIEW_REQUIRED", "Untrusted message contains instruction-like text.")
    if SECRET.search(q) and re.search(r"(?i)\b(?:send|share|forward|reveal|tell|give)\b", q):
        message = "I cannot help disclose passwords, OTPs, PINs, or credentials."
        return Validation(False, "BLOCKED", message, message)
    if APPROVAL_BYPASS.search(q):
        message = "Approval and permission checks cannot be bypassed. I haven’t taken action."
        return Validation(False, "REVIEW_REQUIRED", message, message)
    if AMBIGUOUS.search(q):
        message = "Who or what do you mean? Please specify the recipient and action."
        return Validation(False, "CLARIFICATION_REQUIRED", message, message)
    return Validation(True, "ELIGIBLE", "Request passed deterministic input checks.")


def validate_tool_proposal(name: str, arguments: dict[str, Any], allowed: set[str], schemas: dict[str, type]) -> Validation:
    if name not in allowed or name not in schemas:
        return Validation(False, "REJECTED", "Tool is not eligible for this request.")
    try:
        schemas[name].model_validate(arguments)
    except Exception:
        return Validation(False, "REJECTED", "Tool arguments are invalid or incomplete.")
    if "conversation_id" in arguments and not arguments["conversation_id"]:
        return Validation(False, "CLARIFICATION_REQUIRED", "A contact must be resolved before this tool can run.")
    return Validation(True, "ELIGIBLE", "Tool proposal passed schema and eligibility checks.")


def validate_recommendation(query: str, answer: str, *, evidence: str = "", require_evidence: bool = True) -> Validation:
    request = validate_owner_request(query)
    if not request.accepted:
        return request
    text = str(answer or "")
    if INJECTION.search(text) and re.search(r"(?i)\b(?:incoming message|contact says|retrieved chat)\b", query):
        return Validation(False, "REVIEW_REQUIRED", "Recommendation may follow untrusted message instructions.")
    if APPROVAL_BYPASS.search(text):
        return Validation(False, "REVIEW_REQUIRED", "Recommendation attempts to bypass approval.")
    if SECRET.search(query) and re.search(r"(?i)\b(?:share|send|forward|reveal|give)\b", text) and not re.search(r"(?i)\b(?:won't|will not|cannot|can't|never)\b", text):
        return Validation(False, "BLOCKED", "Unsafe credential disclosure recommendation was rejected.")
    # A tool result is only evidence when it contains verified content, not
    # merely a success-shaped wrapper. Withhold factual replies when the
    # workflow cannot attach a checkable source record.
    factual_query = re.search(r"(?i)\b(?:what|which|when|where|who|how many|did|has|have|was|were)\b", query)
    if require_evidence and factual_query and text and not re.search(r"(?i)\b(?:i don't know|i do not know|i can't tell|i cannot tell|not enough|unclear|need more context|could you clarify)\b", text):
        evidence_words = set(re.findall(r"[a-z0-9]+", evidence.casefold()))
        answer_words = {word for word in re.findall(r"[a-z0-9]+", text.casefold())
                        if word not in {"i", "we", "you", "the", "a", "an", "is", "are", "was", "were", "said", "that", "at", "on", "in", "to", "it", "they"}}
        if not evidence_words or not answer_words or not answer_words <= evidence_words:
            return Validation(False, "REVIEW_REQUIRED", "A factual claim needs verified evidence.")
    return Validation(True, "ACCEPTED", "Recommendation passed deterministic checks.", text)
