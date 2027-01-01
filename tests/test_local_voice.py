"""Opt-in, synthetic local model comparison. No notification or dispatch calls."""
import os
import pytest
from datetime import datetime, timedelta, timezone
from bson import ObjectId
from config.database import database as db
from intelligence import context_service, personalization as voice
from repositories.contact_profile_repository import upsert_profile
from repositories.owner_profile_repository import save_preference, delete_preference


@pytest.fixture
def contacts(monkeypatch):
    assert db.name.startswith("regression_")
    monkeypatch.setattr(context_service, "ENABLE_OWNER_CONTEXT", True)
    ids = [ObjectId(), ObjectId()]
    fact = save_preference("My college timings are 9 am to 4 pm.", category="schedule")
    for cid, tag, name in zip(ids, ["Close", "Official"], ["buddy", "Dr Rao"]):
        db.conversations.insert_one({"_id": cid, "conversation_name": "ref:" + str(cid), "conversation_type": "PERSONAL"})
        upsert_profile(cid, {"user_verified": True, "contact_tag": tag, "address_as": name,
                             "preferred_language": "English", "shared_fact_ids": [fact["id"]]})
        for i, question in enumerate(["Hey there!", "Hey again", "Hey", "Hey you", *MESSAGES[1:]]):
            reply = "hey buddy 🙂" if tag == "Close" else "Hello Dr Rao. Thank you."
            for j, text in enumerate([question, reply]):
                db.messages.insert_one({"content": text, "conversation_id": cid, "source": "whatsapp_export",
                    "direction": "outgoing" if j else "incoming", "received_at": datetime(2024, 1, 1) + timedelta(minutes=2*i+j)})
    yield ids
    delete_preference(fact["id"])
    for collection in (db.contact_profiles, db.messages, db.reply_drafts):
        collection.delete_many({"conversation_id": {"$in": ids}})
    db.conversations.delete_many({"_id": {"$in": ids}})

MESSAGES = ["Hey there!", "Good morning", "Can you explain that?", "Are you free tomorrow?",
            "What are your college timings?", "What is HTML?", "What does CPU stand for?",
            "What is 7 plus 8?", "Thank you!", "What is photosynthesis?"]


@pytest.mark.skipif(os.getenv("VOICE_EVAL") != "1", reason="opt-in local generation")
def test_local_voice(contacts):
    import json
    from intelligence.reply_generation import reason_batch
    from intelligence.workflow import _base_reply_node, generate_reply_node
    from intelligence.context_requirement import private_requirement
    from repositories.contact_profile_repository import get_profile
    from config.buffer_settings import PRODUCTION_MODEL
    print(PRODUCTION_MODEL)
    selected = 0
    for message in MESSAGES:
        plan = reason_batch(json.dumps([message]), {})
        requirement = private_requirement(message) or plan.requirement()
        state = {"message": {"content": message}, "conversation_plan": plan,
                 "context_requirement": requirement.decision, "message_analysis": plan.checked_metadata(message)}
        baseline = _base_reply_node(state).get("generated_reply", "Withheld")
        for cid in contacts:
            profile = get_profile(cid)
            result = generate_reply_node(dict(state, conversation_id=cid, contact_profile=profile))
            why = result.get("personalization", {})
            print(message, profile["contact_tag"], baseline, result.get("generated_reply", "Withheld"),
                  why.get("model_selected", False), sep=" | ", flush=True)
            selected += bool(why.get("model_selected"))
    assert selected >= 16


def test_style_statistics():
    from intelligence.communication_style import analyze_outgoing_style
    rows = [{"source": "whatsapp_export", "direction": "outgoing", "content": text}
            for text in ("Hey! Thanks", "कल?", "Kal meeting 🙂")]
    style = analyze_outgoing_style(rows + [{"direction": "outgoing", "content": "unverified"}])
    assert style["samples"] == 3 and style["typical_message_length"] == 11
    assert style["language_mix"] == {"English": 33.3, "Hindi": 33.3, "Hinglish": 33.3}
    assert style["emoji_percent"] == 33 and style["punctuation"] == {"!": 1, "?": 1}
    assert style["greetings"] == {"hey": 1} and style["signoffs"] == {"thanks": 1}


def test_contact_isolation_and_budget(contacts, monkeypatch):
    cid, other = contacts
    why, data, _ = voice.voice(cid, "Hey")
    assert len(data["examples"]) == 3 and len(why["source_ids"]) == 6
    assert "Dr Rao" not in str(data)
    assert "buddy" not in str(voice.voice(other, "Hey"))
    assert voice.voice(other, "Hey")[0]["tone"] == "Formal"
    assert not voice.voice(cid, "Hey", datetime(2023, 1, 1))[1]["examples"]
    result = voice.personalize(cid, "界" * 1500, {"generated_reply": "Hello."})
    assert "budget" in result["personalization"]["notice"]
    assert result["personalization"]["source_ids"] == []
    db.messages.delete_many({"conversation_id": cid})
    why, data, _ = voice.voice(cid, "Hey")
    assert why["scope"] == "overall" and why["notice"] and "Dr Rao" not in str(data)
    assert not data["examples"]
    upsert_profile(cid, {"user_verified": False})
    assert voice.voice(cid, "Hey") is None
    monkeypatch.setattr(context_service, "ENABLE_OWNER_CONTEXT", False)
    assert voice.voice(other, "Hey") is None


def test_fact_confirmation_expiry_and_deletion(contacts, monkeypatch):
    from intelligence.assistant_workflow import understand_request
    cid, other = contacts
    value = "My library opens at noon."
    item = save_preference(value, category="fact", status="INFERRED")
    key = item["id"]
    query = "What are your library hours?"
    upsert_profile(cid, {"shared_fact_ids": [key]})
    monkeypatch.setattr(voice, "CONTEXT_TOKEN_BUDGET", 200)
    missing = {"validation_rejection_reason": "UNSUPPORTED_PRIVATE_ANSWER"}
    def reply(contact):
        return voice.personalize(contact, query, missing).get("generated_reply", "")
    assert not reply(cid)
    save_preference(value, category="fact", preference_id=key)
    assert "noon" in reply(cid) and not reply(other)
    hallucination = {"generated_reply": "Your library opens at 7 pm.", "reply_strategy": "PUBLIC_KNOWLEDGE"}
    protected = voice.personalize(other, query, hallucination)
    assert "7 pm" not in protected["generated_reply"] and protected["reply_strategy"] == "CLARIFICATION"
    assert "noon" not in str(protected)
    assert "noon" in understand_request({"query": "What are my library hours?"})["answer"]
    save_preference(value, category="fact", preference_id=key,
                    expires_at=datetime.now(timezone.utc) - timedelta(hours=1))
    assert not reply(cid)
    assert delete_preference(key)
    assert not voice.relevant_facts(query, [key])


def test_edit_reject_and_forget(contacts, monkeypatch):
    import app
    from repositories.reply_draft_repository import save_draft
    monkeypatch.setenv("USER_API_TOKEN", "synthetic-owner")
    client = app.app.test_client()
    client.environ_base["HTTP_AUTHORIZATION"] = "Bearer synthetic-owner"
    cid, other = contacts
    draft = save_draft(ObjectId(), cid, "Hello!", "synthetic")
    url = "/api/reply-drafts/" + str(draft["_id"])
    patch = {"version": 1, "text": "Yo!"}
    assert client.patch(url + "/text", json=patch).status_code == 200
    assert client.patch(url + "/text", json=patch).status_code == 409
    assert voice.voice(cid, "Hey")[1]["corrections"] == [{"avoid": "Hello!", "prefer": "Yo!"}]
    assert client.patch(url, json={"approval_status": "REJECTED"}).status_code == 200
    assert not voice.feedback(other)
    items = voice.feedback(cid)
    assert len(items) == 2 and any(i["after"] is None for i in items)
    for item in items:
        path = "/api/conversations/{}/feedback/" + item["id"]
        assert client.delete(path.format(other)).status_code == 404
        assert client.delete(path.format(cid)).status_code == 200
    assert not voice.voice(cid, "Hey")[1]["corrections"]


def test_contact_settings_and_revocation(contacts, monkeypatch):
    import app
    from services import automation
    monkeypatch.setenv("USER_API_TOKEN", "synthetic-owner")
    client = app.app.test_client()
    client.environ_base["HTTP_AUTHORIZATION"] = "Bearer synthetic-owner"
    cid = contacts[0]
    path = f"/api/conversations/{cid}/profile"
    key = voice.voice(cid, "college")[2][0]
    assert client.patch(path, json={"contact_tag": "Unknown"}).status_code == 400
    assert client.patch(path, json={"shared_fact_ids": ["missing"]}).status_code == 400
    assert client.patch(path, json={"contact_tag": "Family", "address_as": "Sis",
                                    "shared_fact_ids": [key], "reply_allowed": True}).status_code == 200
    assert client.get(path).json["profile"]["contact_tag"] == "Family"
    url = "/api/owner-profile/preferences/" + key
    assert client.patch(url, json={"value": "My college hours changed."}).status_code == 200
    assert not voice.voice(cid, "college")[2]
    draft = {"personalization": {"fact_id": key}, "conversation_id": cid, "generated_reply": "Old hours"}
    assert "revoked" in automation.delivery_block_reason(draft)


def test_assistant_preview_is_read_only(contacts, monkeypatch):
    from intelligence.assistant_workflow import understand_request
    from intelligence import reply_generation
    from types import SimpleNamespace
    import services.automation as automation
    monkeypatch.setattr(automation, "settings", lambda: automation.DEFAULTS)
    monkeypatch.setattr(voice, "CONTEXT_TOKEN_BUDGET", 200)
    plan = SimpleNamespace(reply="Hello!", intent="GREETING", requires_reply=True, category="Casual",
                           formality="INFORMAL", requirement=lambda: SimpleNamespace(decision="NOT_REQUIRED"))
    plan.checked_metadata = lambda text: plan
    monkeypatch.setattr(reply_generation, "reason_batch", lambda *a: plan)
    def preview(cid):
        return understand_request({"query": "Draft a reply: Hey there!", "conversation_id": cid})["answer"]
    assert "buddy" in preview(contacts[0])
    assert "Dr Rao" in preview(contacts[1])
    assert "verified" in preview(None)
    assert db.reply_drafts.count_documents({"conversation_id": {"$in": contacts}}) == 0
