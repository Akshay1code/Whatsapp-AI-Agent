from datetime import datetime, timezone
from uuid import uuid4

import pytest
from bson import ObjectId

from config.database import database as db
from intelligence import assistant_workflow as workflow
from intelligence.assistant_routing import route_query
from services import assistant_tools as tools, assistant_service


@pytest.fixture
def contact():
    name = "Rahul" + uuid4().hex[:8]
    cid = db.conversations.insert_one({"conversation_name": name, "display_name": name,
                                       "conversation_type": "PERSONAL"}).inserted_id
    mid = db.messages.insert_one({"conversation_id": cid, "content": "Exam at 1530",
        "received_at": datetime.now(timezone.utc), "sender_name": name, "message_type": "TEXT"}).inserted_id
    yield name, cid, mid
    db.messages.delete_many({"conversation_id": cid})
    db.message_analysis.delete_many({"conversation_id": cid})
    db.conversations.delete_one({"_id": cid})


def test_verified_tools(contact, monkeypatch):
    name, cid, mid = contact
    monkeypatch.setattr(tools, "semantic_search", lambda *args: [db.messages.find_one({"_id": mid})])
    for rows in (tools._get_recent_messages(str(cid)), tools._search_conversation(str(cid), "exam")):
        assert set(rows[0]) == {"sender", "content", "received_at", "message_id", "source_message_ids"}
        assert workflow._verified_records(rows, cid)[0]["message_id"] == str(mid)
        assert not workflow._verified_records(rows, ObjectId())
        assert not workflow._verified_records([dict(rows[0], content="fabricated")], cid)


@pytest.mark.parametrize("query,route", [
    ("Did Rahul ask me about the exam?", "HISTORICAL_RETRIEVAL"),
    ("What time is my meeting with Priya?", "HISTORICAL_RETRIEVAL"),
    ("Summarize my chats", "HISTORICAL_RETRIEVAL"),
    ("Rahul ne kya bola?", "HISTORICAL_RETRIEVAL"),
    ("राहुल ने क्या कहा?", "HISTORICAL_RETRIEVAL"),
    ("any pending replies?", "ANALYTICS"),
    ("किसे जवाब देना बाकी है?", "ANALYTICS"),
    ("भारत की राजधानी क्या है?", "GENERAL_QUESTION"),
    ("What did Newton discover?", "GENERAL_QUESTION"),
])
def test_routes(query, route):
    assert route_query(query)[0] == route


def test_resolve_and_clarify(contact):
    name, cid, _ = contact
    state = {"query": f"Did {name} ask me about exams?"}
    assert workflow.understand_request(state)["conversation_id"] == cid
    other = db.conversations.insert_one({"conversation_name": name + " Kumar",
        "display_name": name + " Kumar", "conversation_type": "PERSONAL"}).inserted_id
    try:
        result = workflow.understand_request(state)
        assert not result["planned_calls"] and "which" in result["answer"].lower()
    finally:
        db.conversations.delete_one({"_id": other})


def test_followup(contact, monkeypatch):
    name, cid, _ = contact
    seen = []
    def invoke(state):
        seen.append(state)
        return {"answer": "Exam", "conversation_id": cid}
    monkeypatch.setattr(assistant_service.assistant_workflow, "invoke", invoke)
    sid = assistant_service.chat(f"What did {name} say?")["session_id"]
    assistant_service.chat("what time?", sid)
    assert seen[-1]["history"][-1]["content"] == "Exam"
    assert workflow.understand_request(seen[-1])["conversation_id"] == cid


def test_budget(contact):
    _, cid, mid = contact
    db.messages.update_one({"_id": mid}, {"$set": {"content": "Exam " + "न" * 6000}})
    rows = tools._get_recent_messages(str(cid))
    payload, cut = workflow.pack_records(rows, 800)
    assert cut and len(payload.encode()) <= 800 and "Exam" in payload


def test_priority(contact):
    _, cid, mid = contact
    db.message_analysis.insert_one({"conversation_id": cid, "message_id": mid, "analysis": {"priority": "HIGH"}})
    assert tools._get_important_messages(str(cid))[0]["message_id"] == str(mid)


def test_public_question_keeps_tools_idle():
    for query in ("What is a pending transaction?", "What did Newton discover?", "संदेश का अर्थ क्या है?"):
        assert not workflow.understand_request({"query": query})["planned_calls"]
        assert route_query(query)[0] == "GENERAL_QUESTION"


def test_ambiguous_followup_uses_full_name(contact):
    name, cid, _ = contact
    other = db.conversations.insert_one({"conversation_name": name + " Kumar",
        "display_name": name + " Kumar", "conversation_type": "PERSONAL"}).inserted_id
    try:
        query = f"What did {name} say?"
        clarification = workflow.understand_request({"query": query})
        state = {"query": name + " Kumar", "history": [
            {"role": "user", "content": query}, {"role": "assistant", "content": clarification["answer"]}]}
        assert workflow.understand_request(state)["conversation_id"] == other
    finally:
        db.conversations.delete_one({"_id": other})
