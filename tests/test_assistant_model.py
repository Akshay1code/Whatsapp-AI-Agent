"""Run separately with -m integration against the isolated regression database."""
from datetime import datetime, timezone
import pytest
from config.database import database as db
from config.buffer_settings import ASSISTANT_MODEL
from services.assistant_service import chat


@pytest.mark.integration
def test_local_assistant():
    assert db.name.startswith("regression_")
    print("Model", ASSISTANT_MODEL)
    cid = db.conversations.insert_one({"conversation_name": "Rahul", "display_name": "Rahul",
                                       "conversation_type": "PERSONAL"}).inserted_id
    mid = db.messages.insert_one({"conversation_id": cid, "sender_name": "Rahul",
        "content": "Is the exam at 3 PM?", "received_at": datetime.now(timezone.utc),
        "direction": "incoming", "message_type": "TEXT"}).inserted_id
    draft = db.reply_drafts.insert_one({"conversation_id": cid, "message_id": mid,
        "approval_status": "PENDING_APPROVAL", "updated_at": datetime.now(timezone.utc)}).inserted_id
    sid = None
    try:
        for question, expected in [
            ("Did Rahul ask me about the exam?", "exam"),
            ("what time?", "3"),
            ("Rahul ne kya bola?", "exam"),
            ("Summarize my chats", "exam"),
            ("any pending replies?", "pending"),
        ]:
            result = chat(question, sid)
            sid = result["session_id"]
            assert result["tools_used"]
            assert expected in result["answer"].casefold() or (expected == "exam" and "परीक्षा" in result["answer"])
            print("Passed", question)
    finally:
        db.reply_drafts.delete_one({"_id": draft})
        db.messages.delete_one({"_id": mid})
        db.conversations.delete_one({"_id": cid})
        db.assistant_sessions.delete_one({"session_id": sid})
