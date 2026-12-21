from datetime import datetime, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "backend"))

from services import message_analysis_service as service


def test_batch_processing_is_idempotent_at_worker_boundary(monkeypatch):
    messages = [
        {"_id": "m2", "conversation_id": "c1", "received_at": datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc), "content": "second", "message_type": "TEXT"},
        {"_id": "m1", "conversation_id": "c1", "received_at": datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc), "content": "first", "message_type": "TEXT"},
    ]
    monkeypatch.setattr(service, "get_message", lambda message_id: next((m for m in messages if m["_id"] == message_id), None))
    calls = []
    monkeypatch.setattr(service, "run_batch", lambda batch, batch_id: calls.append((batch, batch_id)) or {})
    monkeypatch.setattr(service, "enqueue_memory_job", lambda *args: None)
    finished = []
    monkeypatch.setattr(service, "finish_batch", lambda batch_id, status, error=None: finished.append((batch_id, status)))

    service.process_batch({"batch_id": "b1", "message_ids": ["m2", "m1"]})

    assert len(calls) == 1
    assert [item["_id"] for item in calls[0][0]] == ["m1", "m2"]
    assert finished == [("b1", "COMPLETED")]


def test_trailing_media_does_not_suppress_text(monkeypatch):
    messages = [
        {"_id": "text", "conversation_id": "c1", "received_at": datetime(2026, 1, 1, tzinfo=timezone.utc), "content": "hello", "message_type": "TEXT"},
        {"_id": "sticker", "conversation_id": "c1", "received_at": datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc), "content": "sticker", "message_type": "STICKER"},
    ]
    monkeypatch.setattr(service, "get_message", lambda message_id: next(m for m in messages if m["_id"] == message_id))
    captured = []
    monkeypatch.setattr(service, "run_batch", lambda batch, batch_id: captured.append(batch) or {})
    monkeypatch.setattr(service, "enqueue_memory_job", lambda *args: None)
    monkeypatch.setattr(service, "finish_batch", lambda *args, **kwargs: None)
    service.process_batch({"batch_id": "b2", "message_ids": ["text", "sticker"]})
    assert [item["_id"] for item in captured[0]] == ["text"]
