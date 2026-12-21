from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "backend"))

from intelligence.retrieval import context_retriever
from intelligence.retrieval.context_builder import build_context, redact


def message(number, conversation="a", minutes=0, content=None):
    return {
        "_id": str(number), "conversation_id": conversation,
        "received_at": datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=minutes),
        "sender_name": "Rahul", "message_type": "TEXT",
        "content": content or f"message {number}",
    }


def test_merges_by_id_orders_and_isolates(monkeypatch):
    current = message("current", minutes=10, content="what about cricket?")
    recent = [message("1", minutes=1), message("2", minutes=2)]
    semantic = [message("2", minutes=2), message("3", minutes=3),
                message("other", conversation="b", minutes=4), current]
    monkeypatch.setattr(context_retriever, "get_history_before", lambda *args, **kwargs: recent)
    monkeypatch.setattr(context_retriever, "semantic_search", lambda *args, **kwargs: semantic)

    result, ids = context_retriever.retrieve_context(current)

    assert ids == ["1", "2", "3"]
    assert [item["_id"] for item in result] == ids


def test_empty_semantic_search_falls_back_to_recent(monkeypatch):
    current = message("current", minutes=5)
    recent = [message("1", minutes=1)]
    monkeypatch.setattr(context_retriever, "get_history_before", lambda *args, **kwargs: recent)
    monkeypatch.setattr(context_retriever, "semantic_search", lambda *args, **kwargs: [])
    result, ids = context_retriever.retrieve_context(current)
    assert ids == ["1"]
    assert result[0]["content"] == "message 1"


def test_ambiguous_conversation_skips_all_retrieval(monkeypatch):
    monkeypatch.setattr(context_retriever, "get_history_before",
                        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError()))
    monkeypatch.setattr(context_retriever, "semantic_search",
                        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError()))
    result, ids = context_retriever.retrieve_context({"_id": "current", "content": "hello"})
    assert result == [] and ids == []


def test_context_redacts_sensitive_data_and_keeps_metadata():
    text = build_context([message("1", content="OTP 123456 password: hunter2")])
    assert "123456" not in text and "hunter2" not in text
    assert "Sender: Rahul" in text
    assert "Type: TEXT" in text
    assert "Timestamp:" in text
    assert redact("token=abc123") == "[REDACTED]"
