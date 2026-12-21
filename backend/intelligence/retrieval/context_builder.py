"""Safe, compact prompt context formatting."""
import re
from config.buffer_settings import CONTEXT_OUTPUT_RESERVE, CONTEXT_SYSTEM_RESERVE, CONTEXT_TOKEN_BUDGET

SECRET_PATTERNS = [
    re.compile(r"(?i)(?:sk-|ghp_|eyJ)[A-Za-z0-9_.-]{12,}"),
    re.compile(r"[\w.+-]+@[\w.-]+"),
    re.compile(r"(?<!\w)\+?\d(?:[ -]?\d){8,18}(?!\w)"),
    re.compile(r"""(?i)\b(?:bearer|pin|password|passcode|passwd|credential|token|secret|api[_ -]?key|otp)\b["']?\s*(?:is\b|[:=])?\s*["']?[^\s,;"']+"""),
    re.compile(r"\b\d{4,8}\b"),
    re.compile(r"(?i)\b(otp|password|passwd|token|secret|api[_ -]?key|credential)\b\s*[:=]?\s*\S+"),
]


def redact(value):
    text = str(value or "")
    for pattern in SECRET_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    return text


def _line(item):
    fields = [f"Timestamp: {item.get('received_at')}",
              f"Sender: {redact(item.get('sender_name'))}"]
    if item.get("direction"):
        fields.append(f"Direction: {redact(item.get('direction'))}")
    fields.extend([f"Type: {redact(item.get('message_type'))}",
                   f"Content: {redact(item.get('content'))}"])
    return " | ".join(fields)


def build_context(messages, max_chars=10500):
    context = "\n".join(_line(message) for message in messages)
    if len(context) > max_chars:
        raise ValueError("Context exceeds character limit")
    return context


def format_current_message(message):
    return _line(message)


def estimate_tokens(text):
    """Conservative token estimate for multilingual text when a tokenizer is unavailable."""
    return max(1, len(str(text or "").encode("utf8")))


def build_budgeted_context(latest_messages, recent_messages, semantic_messages,
                           memories, profile, token_budget=None):
    budget = min(4096, token_budget or CONTEXT_TOKEN_BUDGET)
    available = budget - CONTEXT_SYSTEM_RESERVE - CONTEXT_OUTPUT_RESERVE
    sections = {}
    metrics = {"budget_tokens": budget, "omitted": 0, "sources": []}

    def include(name, line, item):
        section = sections.setdefault(name, [])
        section.append(line)
        if estimate_tokens(render()) > available:
            section.pop()
            metrics["omitted"] += 1
            return False
        if item.get("_id"):
            metrics["sources"].append(str(item["_id"]))
        return True

    def render():
        return "\n\n".join(name + ":\n" + "\n".join(lines)
                            for name, lines in sections.items() if lines)

    for item in latest_messages:
        if not include("Current batch", _line(item), item):
            return "", {**metrics, "oversized": True, "context_tokens": 0}

    groups = {
        "Relevant history": [(item, _line(item)) for item in semantic_messages],
        "Recent": [(item, _line(item)) for item in reversed(recent_messages)],
        "Memory": [], "Inferred summary": [], "Preferences": [],
    }
    for item in memories:
        name = "Inferred summary" if item.get("memory_type") == "CONVERSATION_SUMMARY" else "Memory"
        groups[name].append(({}, redact(item.get("verification_status", "INFERRED") + " " + str(item.get("content")))))
    if profile and profile.get("user_verified") is True:
        for key in ("relationship_type", "preferred_language", "communication_style"):
            if profile.get(key):
                groups["Preferences"].append(({}, redact(f"{key}: {profile[key]}")))
    # Round robin gives each section a turn and redistributes unused space.
    for index in range(max(map(len, groups.values()))):
        for name in ("Preferences", "Relevant history", "Recent", "Memory", "Inferred summary"):
            rows = groups[name]
            if index < len(rows):
                item, line = rows[index]
                if str(item.get("_id")) not in metrics["sources"]:
                    include(name, line, item)
    context = render()
    metrics["section_bytes"] = {key: len("\n".join(lines).encode("utf8"))
                                for key, lines in sections.items()}
    return context, {**metrics, "context_tokens": estimate_tokens(context)}
