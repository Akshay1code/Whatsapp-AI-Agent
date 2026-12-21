from datetime import datetime, timezone

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "backend"))

from services.message_analysis_service import build_context, redact


def test_redacts_otp_and_credentials():
    value = "OTP 123456; password: hunter2; token=abc123"
    result = redact(value)
    assert "123456" not in result
    assert "hunter2" not in result
    assert "abc123" not in result


def test_context_keeps_sender_type_content_and_time_in_order():
    history = [
        {"sender_name": "Rahul", "message_type": "TEXT", "content": "First",
         "received_at": datetime(2026, 1, 1, tzinfo=timezone.utc)},
        {"sender_name": "Rahul", "message_type": "PHOTO", "content": "Caption",
         "received_at": datetime(2026, 1, 2, tzinfo=timezone.utc)},
    ]
    result = build_context(history)
    assert result.index("First") < result.index("Caption")
    assert "Sender: Rahul" in result
    assert "Type: PHOTO" in result
    assert "2026-01-02" in result
