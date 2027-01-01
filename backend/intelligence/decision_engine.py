import re

from intelligence.retrieval.context_builder import redact

DECISIONS = {"FALLBACK_REPLY_WITH_ALERT", "IGNORE", "NO_REPLY_REQUIRED", "REVIEW_REQUIRED", "DRAFT_REPLY", "NOTIFY_USER"}
UNSUPPORTED_TYPES = {"STICKER", "GIF", "VOICE_MESSAGE", "VOICE_CALL", "VIDEO_CALL",
                     "VOICE_CALL", "CALL_EVENT", "PHOTO_IN_ONCE", "VIDEO_IN_ONCE"}


def is_sensitive(content):
    text = str(content or "")
    return redact(text) != text or bool(re.search(
        r"(?i)\b(?:otp|pin|password|passcode|verification code|passwd|credential|api[_ -]?key|token)\b", text))


def risky(text):
    return bool(re.search(
        r"(?i)(?:[$\u20b9]|\b(?:pay(?:ment)?|bank|loan|cash|money|transfer|upi|refund|salary|"
        r"medical|diagnosis|hospital|private|confidential|legal|location|address|available|"
        r"promise|agree|commit|will you|can you come|meet me|paisa|paise|bhej|aaoge|free tonight|"
        r"ignore .*instructions|password|otp|credential|pin)\b|\u092a\u0948\u0938|\u092c\u0948\u0902\u0915)",
        str(text or "")))


def evaluate_policy(message, analysis):
    message_type = message.get("message_type")
    if message.get("conversation_type") == "UNRESOLVED" or message.get("unresolved_identity"):
        return "NOTIFY_USER", "Unresolved WhatsApp notification identity requires manual review"
    if message_type in UNSUPPORTED_TYPES:
        return "IGNORE", "Unsupported media or call notification"
    content = str(message.get("content") or "")
    if is_sensitive(content):
        return "IGNORE", "Sensitive or OTP-like content cannot trigger a reply"
    profile = message.get("contact_profile") or {}
    cfg = message.get("automation") or {}
    if risky(content) or str(getattr(analysis, "category", "")).lower() in [
            item.lower() for item in cfg.get("blocked_categories", [])]:
        return "NOTIFY_USER", "Sensitive topic or personal commitment"
    if not analysis or not analysis.requires_reply:
        return "NO_REPLY_REQUIRED", "The message does not require a response"
    if cfg.get("kill_switch") or cfg.get("mode") == "ANALYSIS_ONLY" or profile.get("reply_allowed") is False:
        return "NOTIFY_USER", "Reply generation disabled"
    if message.get("conversation_type") == "GROUP":
        return "REVIEW_REQUIRED", "Group replies are disabled by default"
    profile = message.get("contact_profile") or {}
    relationship = str(profile.get("relationship_type") or "").upper()
    if relationship in {"ACADEMIC", "PROFESSIONAL"}:
        return "REVIEW_REQUIRED", "Academic or professional relationship requires review"
    category = str(analysis.category or "").casefold()
    if category in {"academic", "professional", "official"}:
        return "REVIEW_REQUIRED", "Academic or official communication requires review"
    if getattr(analysis, "formality", "") == "FORMAL" or getattr(analysis, "intent", "") == "REQUEST":
        return "REVIEW_REQUIRED", "Formal message or request for action"
    if (cfg.get("mode") == "SELECTIVE_AUTO_REPLY" and profile.get("user_verified") is True
            and profile.get("reply_allowed") and profile.get("auto_reply_allowed")
            and relationship in ("FRIEND", "FAMILY") and getattr(analysis, "intent", "") == "QUESTION"
            and getattr(analysis, "formality", "") == "INFORMAL" and not message.get("has_history")
            and message.get("context_requirement") != "NOT_REQUIRED"):
        return "FALLBACK_REPLY_WITH_ALERT", "No supported answer, review neutral acknowledgement"
    if not profile.get("user_verified") or not profile.get("auto_reply_allowed"):
        return "REVIEW_REQUIRED", "Contact is not explicitly authorized for automatic replies"
    return "DRAFT_REPLY", "Explicitly authorized contact; evaluate the draft under delivery policy"
