"""Track what sources were captured without claiming a complete chat history."""
from datetime import datetime, timezone

from config.database import conversations_collection


def add_capture_source(conversation_id, source, completeness, details=None):
    if completeness not in {"INCOMPLETE", "UNKNOWN", "COMPLETE"}:
        raise ValueError("Invalid capture completeness")
    current = conversations_collection.find_one({"_id": conversation_id},
        {"context_capture_sources": 1, "context_completeness": 1}) or {}
    sources = list(current.get("context_capture_sources", []))
    if not any(item.get("source") == source for item in sources):
        sources.append({"source": source, "completeness": completeness,
                        "details": details or "", "recorded_at": datetime.now(timezone.utc)})
    states = {item.get("completeness", "UNKNOWN") for item in sources}
    # No available ingestion path establishes that every message was captured.
    status = "INCOMPLETE" if "INCOMPLETE" in states else "UNKNOWN"
    conversations_collection.update_one({"_id": conversation_id}, {"$set": {
        "context_capture_sources": sources, "context_completeness": status,
        "context_completeness_updated_at": datetime.now(timezone.utc),
        "context_completeness_reason": "Notification and imported chat history may omit incoming or manually sent messages."}})
    return status
