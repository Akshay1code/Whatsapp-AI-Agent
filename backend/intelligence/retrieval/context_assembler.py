from intelligence.retrieval.context_builder import build_context_sections
from repositories.contact_profile_repository import get_profile
from repositories.memory_repository import get_memories
from repositories.summary_repository import get_summary


def assemble_context(conversation_id, recent_messages, semantic_messages,
                     current_messages=None, include_metrics=False, fallback_profile=None, structured=False):
    try:
        profile = get_profile(conversation_id) or {}
    except Exception:
        profile = {}
    if not profile and fallback_profile and fallback_profile.get("user_verified") is True:
        if fallback_profile.get("conversation_id", conversation_id) == conversation_id:
            profile = fallback_profile
    try:
        memories = get_memories(conversation_id, limit=12)
    except Exception:
        memories = []
    try:
        summary = get_summary(conversation_id) or {}
    except Exception:
        summary = {}
    if current_messages and current_messages[0].get("received_at"):
        from datetime import timezone

        def utc(value):
            return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)

        cutoff = utc(current_messages[0]["received_at"])
        memories = [m for m in memories if not m.get("updated_at") or utc(m["updated_at"]) < cutoff]
        if summary.get("updated_at") and utc(summary["updated_at"]) >= cutoff:
            summary = {}
    if summary.get("summary"):
        memories = [{"updated_at": summary.get("updated_at"),
                     "memory_type": "CONVERSATION_SUMMARY",
                     "content": summary["summary"]}] + memories
    context, metrics = build_context_sections(
        current_messages or [], recent_messages, semantic_messages, memories, profile
    )
    output = context if structured else context.render()
    return (output, profile, memories, metrics) if include_metrics else (output, profile, memories)
