from datetime import datetime, timedelta, timezone

from intelligence import context_service
from repositories import owner_profile_repository as repo


class FakeCollection:
    def __init__(self):
        self.doc = None

    def find_one(self, query):
        return self.doc

    def update_one(self, query, update, upsert=False):
        if self.doc is None:
            self.doc = dict(update.get("$setOnInsert", {}))
        self.doc.update(update.get("$set", {}))


def test_owner_preference_confirmation_expiry_and_delete(monkeypatch):
    monkeypatch.setattr(context_service, "ENABLE_OWNER_CONTEXT", True)
    coll = FakeCollection()
    monkeypatch.setattr(repo, "owner_profiles_collection", coll)
    item = repo.save_preference("Use concise Hinglish", status="INFERRED", confidence=.7)
    assert item["status"] == "INFERRED"
    confirmed = repo.save_preference("Use concise Hinglish", status="CONFIRMED",
                                     preference_id=item["id"])
    assert confirmed["status"] == "CONFIRMED"
    expiring = repo.save_preference("Temporary quiet hours", status="CONFIRMED",
                                    expires_at=datetime.now(timezone.utc) - timedelta(days=1))
    monkeypatch.setattr(context_service, "get_owner_profile", repo.get_owner_profile)
    ctx = context_service.build_owner_context("reply", "Write a concise reply", budget=300)
    assert confirmed["id"] in ctx["used_ids"]
    assert expiring["id"] not in ctx["used_ids"]
    assert repo.delete_preference(confirmed["id"])
    assert not repo.delete_preference(confirmed["id"])


def test_owner_context_budget_and_inferred_weak_matching(monkeypatch):
    monkeypatch.setattr(context_service, "ENABLE_OWNER_CONTEXT", True)
    monkeypatch.setattr(context_service, "get_owner_profile", lambda: {"preferences": [
        {"id": "confirmed", "value": "Short answers", "status": "CONFIRMED", "category": "communication"},
        {"id": "inferred", "value": "Likes cricket", "status": "INFERRED"},
        {"id": "huge", "value": "x " * 2000, "status": "CONFIRMED", "category": "communication"},
    ]})
    monkeypatch.setattr(context_service, "list_instructions", lambda: [])
    monkeypatch.setattr(context_service, "get_pending_tasks", lambda *args: [])
    ctx = context_service.build_owner_context("reply", "Write an answer", budget=260)
    assert ctx["token_count"] <= 260
    assert "confirmed" in ctx["used_ids"]
    assert "inferred" not in ctx["used_ids"]
    assert "huge" in ctx["dropped_ids"]


def test_owner_context_feature_flag_and_contact_isolation(monkeypatch):
    from bson import ObjectId
    contact_a, contact_b = ObjectId(), ObjectId()
    monkeypatch.setattr(context_service, "get_owner_profile", lambda: {"preferences": []})
    monkeypatch.setattr(context_service, "list_instructions", lambda: [])
    monkeypatch.setattr(context_service, "get_profile", lambda cid: {"communication_style": "brief"} if cid == contact_a else {})
    monkeypatch.setattr(context_service, "get_latest_messages", lambda cid, limit: [
        {"_id": str(cid), "content": "private scoped message" if cid == contact_a else "other contact secret"}])
    monkeypatch.setattr(context_service, "get_memories", lambda *args, **kwargs: [])
    monkeypatch.setattr(context_service, "get_summary", lambda cid: None)
    monkeypatch.setattr(context_service, "get_pending_tasks", lambda *args: [])
    monkeypatch.setattr(context_service, "ENABLE_OWNER_CONTEXT", False)
    assert context_service.build_owner_context("reply", "x", contact_conversation_id=str(contact_a))["blocks"] == []
    monkeypatch.setattr(context_service, "ENABLE_OWNER_CONTEXT", True)
    ctx = context_service.build_owner_context("reply", "x", contact_conversation_id=str(contact_a))
    text = " ".join(block["text"] for block in ctx["blocks"])
    assert "private scoped message" in text
    assert "other contact secret" not in text
    assert "availability" in text


def test_mandatory_context_never_silently_dropped(monkeypatch):
    monkeypatch.setattr(context_service, "ENABLE_OWNER_CONTEXT", True)
    monkeypatch.setattr(context_service, "get_owner_profile", lambda: {"preferences": []})
    monkeypatch.setattr(context_service, "list_instructions", lambda: [{"id": "must", "status": "ACTIVE",
        "owner_confirmed": True, "action": "DECLINE", "activity": "cricket", "start_date": "2027-01-01",
        "end_date": "2027-01-31", "original_text": "A long confirmed owner instruction" * 10}])
    monkeypatch.setattr(context_service, "get_pending_tasks", lambda *args: [])
    ctx = context_service.build_owner_context("reply", "cricket", budget=20)
    assert ctx["over_budget"] is True
    assert "must" in ctx["used_ids"]
    assert ctx["token_count"] > ctx["token_budget"]


def test_active_instruction_precedes_conflicting_historical_commitment(monkeypatch):
    monkeypatch.setattr(context_service, "ENABLE_OWNER_CONTEXT", True)
    monkeypatch.setattr(context_service, "get_owner_profile", lambda: {"preferences": []})
    monkeypatch.setattr(context_service, "list_instructions", lambda: [{"id": "current", "status": "ACTIVE",
        "owner_confirmed": True, "action": "DECLINE", "activity": "cricket", "start_date": "2027-01-01",
        "end_date": "2027-01-31", "original_text": "Decline cricket this week"}])
    monkeypatch.setattr(context_service, "get_pending_tasks", lambda *args: [])
    monkeypatch.setattr(context_service, "get_memories", lambda *args, **kwargs: [{"_id": "past",
        "memory_type": "COMMITMENT", "content": "Previously accepted cricket"}])
    monkeypatch.setattr(context_service, "get_profile", lambda cid: {})
    monkeypatch.setattr(context_service, "get_latest_messages", lambda *args, **kwargs: [])
    monkeypatch.setattr(context_service, "get_summary", lambda cid: None)
    from bson import ObjectId
    ctx = context_service.build_owner_context("reply", "cricket", contact_conversation_id=ObjectId())
    ids = [item["id"] for item in ctx["blocks"]]
    assert ids.index("current") < ids.index("memory:past")


def test_inferred_memory_cannot_overwrite_confirmed_preference(monkeypatch):
    coll = FakeCollection()
    monkeypatch.setattr(repo, "owner_profiles_collection", coll)
    item = repo.save_preference("Keep replies concise", status="CONFIRMED")
    try:
        repo.save_preference("Make replies long", status="INFERRED", preference_id=item["id"])
    except ValueError:
        pass
    else:
        raise AssertionError("Inferred update replaced confirmed preference")
