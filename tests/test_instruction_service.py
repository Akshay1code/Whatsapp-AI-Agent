from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "backend"))

from intelligence import instruction_service as instructions


class ProfileStore:
    def __init__(self):
        self.value = None

    def update_one(self, query, update, upsert=False):
        if self.value is None:
            self.value = dict(update.get("$setOnInsert", {}))
        self.value.update(update.get("$set", {}))


def setup_store(monkeypatch):
    store = ProfileStore()
    monkeypatch.setattr(instructions, "owner_profiles_collection", store)
    monkeypatch.setattr(instructions, "get_owner_profile", lambda: store.value or {
        "owner_id": "local-owner", "temporary_instructions": []})
    monkeypatch.setattr(instructions, "ENABLE_OWNER_CONTEXT", True)
    return store


def test_monday_tuesday_wednesday_specific_exception(monkeypatch):
    setup_store(monkeypatch)
    monday = date(2027, 1, 4)
    instructions.create_instruction({"action": "ACCEPT", "activity": "cricket",
                                     "start_date": monday.isoformat(), "original_text": "Accept cricket invitations"})
    instructions.create_instruction({"action": "DECLINE", "activity": "cricket",
                                     "start_date": monday.isoformat(), "end_date": "2027-01-10",
                                     "original_text": "Decline cricket this week"})
    instructions.create_instruction({"action": "ACCEPT", "activity": "cricket", "contact_name": "Atharva",
                                     "start_date": "2027-01-09", "end_date": "2027-01-09",
                                     "is_exception": True, "original_text": "Atharva Saturday yes"})
    saturday = instructions.resolve_invitation(contact_name="Atharva", activity="cricket", invitation_date=date(2027, 1, 9))
    sunday = instructions.resolve_invitation(contact_name="Atharva", activity="cricket", invitation_date=date(2027, 1, 10))
    other_saturday = instructions.resolve_invitation(contact_name="Rahul", activity="cricket", invitation_date=date(2027, 1, 9))
    assert saturday["action"] == "ACCEPT"
    assert saturday["status"] == "RESOLVED"
    assert sunday["action"] == "DECLINE"
    assert other_saturday["action"] == "DECLINE"


def test_prior_stage1_single_date_fixture_has_no_sunday_instruction(monkeypatch):
    setup_store(monkeypatch)
    instructions.create_instruction({"action": "ACCEPT", "activity": "cricket",
                                     "start_date": "2027-01-04", "end_date": "2027-01-08",
                                     "original_text": "Accept TestContact cricket Monday through Friday"})
    monday = instructions.resolve_invitation(contact_name="TestContact", activity="cricket", invitation_date=date(2027, 1, 4))
    tuesday = instructions.resolve_invitation(contact_name="TestContact", activity="cricket", invitation_date=date(2027, 1, 5))
    wednesday = instructions.resolve_invitation(contact_name="TestContact", activity="cricket", invitation_date=date(2027, 1, 6))
    assert [monday["action"], tuesday["action"], wednesday["action"]] == ["ACCEPT"] * 3
    assert instructions.resolve_invitation(contact_name="TestContact", activity="cricket",
                                           invitation_date=date(2027, 1, 10))["status"] == "NO_APPLICABLE_INSTRUCTION"


def test_natural_language_scopes_timezone_and_ambiguity(monkeypatch):
    setup_store(monkeypatch)
    wed = datetime(2026, 4, 8, 9, tzinfo=instructions.IST)
    result = instructions.extract_instruction("Atharva Saturday ke liye puche toh haa bolna", now=wed)
    assert result["status"] == "READY"
    assert result["instruction"]["contact_name"] == "Atharva"
    assert result["instruction"]["start_date"] == "2026-04-11"
    stored = instructions.create_instruction(result["instruction"])
    assert stored["expires_at"].astimezone(instructions.IST).date() == date(2026, 4, 11)
    away = instructions.extract_instruction("Kal pura bahar hu.", now=wed)
    assert away["instruction"]["action"] == "DECLINE"
    assert away["instruction"]["start_date"] == "2026-04-09"
    weekly = instructions.extract_instruction("Iss hafte cricket ke liye mana kar dena", now=wed)
    assert weekly["instruction"]["end_date"] == "2026-04-12"
    assert weekly["instruction"]["contact_name"] is None
    assert instructions.extract_instruction("Haan bol dena", now=wed)["status"] == "CLARIFICATION_REQUIRED"
    assert instructions.extract_instruction("Allow automatic replies to everyone", now=wed)["status"] == "CONFIRMATION_REQUIRED"


def test_instruction_expiry_revocation_supersession_and_policy(monkeypatch):
    store = setup_store(monkeypatch)
    old = instructions.create_instruction({"action": "DECLINE", "activity": "cricket",
                                           "start_date": "2027-01-09", "end_date": "2027-01-09"})
    new = instructions.create_instruction({"action": "ACCEPT", "activity": "cricket",
                                           "start_date": "2027-01-09", "end_date": "2027-01-09"})
    rows = instructions.list_instructions()
    assert next(row for row in rows if row["id"] == old["id"])["status"] == "SUPERSEDED"
    assert instructions.resolve_invitation(contact_name="A", activity="cricket", invitation_date=date(2027, 1, 9))["action"] == "ACCEPT"
    assert instructions.resolve_invitation(contact_name="A", activity="cricket", invitation_date=date(2027, 1, 9), system_allowed=False)["status"] == "BLOCKED_BY_POLICY"
    assert instructions.revoke_instruction(new["id"])
    assert instructions.resolve_invitation(contact_name="A", activity="cricket", invitation_date=date(2027, 1, 9))["status"] == "NO_APPLICABLE_INSTRUCTION"
    expired = instructions.create_instruction({"action": "DECLINE", "activity": "cricket",
                                               "start_date": "2020-01-01", "end_date": "2020-01-02"})
    assert next(row for row in instructions.list_instructions() if row["id"] == expired["id"])["status"] == "EXPIRED"


def test_instruction_resolution_respects_feature_flag(monkeypatch):
    monkeypatch.setattr(instructions, "ENABLE_OWNER_CONTEXT", False)
    result = instructions.resolve_message_instruction({"sender_name": "Atharva", "content": "Cricket Saturday?"})
    assert result["status"] == "FEATURE_DISABLED"


def test_contact_scope_uses_canonical_contact_and_reply_does_not_invent_reason(monkeypatch):
    setup_store(monkeypatch)
    instructions.create_instruction({"action": "DECLINE", "activity": "cricket", "contact_name": "Atharva",
                                     "start_date": "2027-01-09", "end_date": "2027-01-09"})
    monkeypatch.setattr(instructions, "_canonical_contact_name", lambda message: "Rahul")
    result = instructions.resolve_message_instruction({"conversation_id": "fake-object-id",
        "sender_name": "Atharva", "content": "Cricket Saturday?",
        "received_at": datetime(2027, 1, 6, 10, tzinfo=instructions.IST)})
    assert result["status"] == "NO_APPLICABLE_INSTRUCTION"
    reply = instructions.render_instruction_reply("DECLINE")
    assert reply == "Is baar nahi, sorry."
    assert "busy" not in reply and "work" not in reply


def test_invalid_structured_instruction_is_rejected(monkeypatch):
    setup_store(monkeypatch)
    try:
        instructions.create_instruction({"action": "MAYBE", "activity": "cricket"})
    except ValueError:
        pass
    else:
        raise AssertionError("Invalid action was accepted")


def test_message_resolver_creates_only_approval_bound_proposal(monkeypatch):
    setup_store(monkeypatch)
    instructions.create_instruction({"action": "ACCEPT", "activity": "cricket", "contact_name": "Atharva",
                                     "start_date": "2027-01-09", "end_date": "2027-01-09"})
    from intelligence import workflow as workflow_module
    fake_analysis = type("Analysis", (), {"category": "Casual", "requires_reply": True,
                                          "intent": "QUESTION", "formality": "INFORMAL"})()
    monkeypatch.setattr(workflow_module, "retrieve_context", lambda message: ([], []))
    from intelligence.retrieval.context_builder import ContextSections
    monkeypatch.setattr(workflow_module, "assemble_context", lambda *args, **kwargs: (
        ContextSections({}, []), incoming_profile, [], {"sources": [], "oversized": False}))
    monkeypatch.setattr(workflow_module, "analyze_message", lambda *args: fake_analysis)
    monkeypatch.setattr(workflow_module, "get_owner_profile", lambda: {"preferences": []})
    monkeypatch.setattr(workflow_module, "save_draft", lambda *args, **kwargs: None)
    monkeypatch.setattr(workflow_module, "save_analysis", lambda *args, **kwargs: None)
    monkeypatch.setattr("services.automation.settings", lambda: {"instruction": {}, "mode": "HUMAN_APPROVAL",
        "kill_switch": False, "blocked_categories": [], "fallback": "Message received."})
    incoming = {"content": "Cricket Saturday khelega?", "message_type": "TEXT", "sender_name": "Atharva",
                "received_at": datetime(2027, 1, 6, 10, tzinfo=instructions.IST),
                "conversation_type": "PERSONAL", "contact_profile": {"user_verified": True,
                "auto_reply_allowed": True, "reply_allowed": True}}
    incoming_profile = incoming["contact_profile"]
    state = {"message_id": "m1", "conversation_id": "cid",
             "message": {**incoming, "_id": "m1", "conversation_id": "cid"},
             "message_analysis": fake_analysis, "conversation_context": "Content: cricket",
             "source_message_ids": ["m1"]}
    result = workflow_module.policy_node(state)
    assert result["instruction_resolution"]["action"] == "ACCEPT"
    assert result["approval_status"] == "PENDING_APPROVAL"
    draft = workflow_module.generate_reply_node({**state, **result})
    assert draft["generated_reply"] == "Haan, chalo!"
    assert result["approval_status"] == "PENDING_APPROVAL"
