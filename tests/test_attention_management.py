from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from config.database import database
from intelligence.schemas import MessageAnalysis
from services import attention_service as attention


def row(content, cid=None):
    cid = cid or ObjectId()
    mid = database.messages.insert_one({"conversation_id": cid, "content": content,
        "message_type": "TEXT", "received_at": datetime.now(timezone.utc),
        "capture_provenance": {"source": "android_notification", "completeness": "INCOMPLETE"}}).inserted_id
    return database.messages.find_one({"_id": mid})


def analysis(*, formality="INFORMAL", priority="LOW", intent="QUESTION"):
    return MessageAnalysis(intent=intent, category="Casual", formality=formality,
                           priority=priority, requires_reply=True)


def test_formality_alone_does_not_create_importance():
    result = attention.interpret({"content": "Please see attached when convenient.",
                                  "conversation_id": ObjectId()}, analysis(formality="FORMAL", priority="HIGH"))
    assert result["kind"] is None


def test_standalone_updates_and_emergency_reports_have_distinct_reply_semantics():
    from intelligence.schemas import ClassifiedBatch
    base = dict(intent="REQUEST", category="Unknown", formality="FORMAL", priority="MEDIUM",
                requires_reply=True)
    for text in ("Your assignment is due in two days.",
                 "Dear Alex, please find the attached report when convenient.",
                 "We are meeting tomorrow at 4 PM."):
        assert not ClassifiedBatch(**base).checked_metadata(text).requires_reply
    emergency = "There has been an accident near the station; someone is bleeding badly."
    assert ClassifiedBatch(**base).checked_metadata(emergency).requires_reply


def test_credible_emergency_is_not_suppressed_by_casual_history():
    result = attention.interpret({"content": "I can't breathe, please help now.",
                                  "conversation_id": ObjectId()}, analysis(priority="LOW"))
    assert result["severity"] == "HIGH"
    assert result["kind"] == "EMERGENCY_REVIEW"


def test_hinglish_active_breathing_distress_is_high_priority():
    result = attention.interpret({"content": "Papa gir gaye, saans nahi aa rahi abhi.",
                                  "conversation_id": ObjectId()}, analysis())
    assert attention.credible_emergency("Papa gir gaye, saans nahi aa rahi abhi.")
    assert result["severity"] == "HIGH"
    assert result["kind"] == "EMERGENCY_REVIEW"


def test_marathi_deadline_pattern_is_eligible_for_reminder():
    message = "प्राध्यापकांनी सांगितले, अहवाल उद्या दुपारी 3:30 पर्यंत सादर करा."
    result = attention.interpret({"content": message, "conversation_id": ObjectId()}, analysis())
    assert attention.DEADLINE.search(message)
    assert result["severity"] == "MEDIUM"
    assert result["kind"] == "REMINDER_SUGGESTION"


def test_incomplete_semantic_context_does_not_fall_back_to_approval():
    result = attention.interpret({"content": "I already handled it in person; no need to send another message.",
        "conversation_id": ObjectId(), "capture_provenance": {"completeness": "INCOMPLETE"}},
        analysis(), workflow_decision="REVIEW_REQUIRED", semantic_attention={
            "proposal": {"requires_reply": True, "requires_reply_uncertain": True,
                "context_sufficiency": "INSUFFICIENT", "owner_relevance": "UNCERTAIN",
                "intent": "REQUEST", "evidence": []},
            "validation": {"valid": False}})
    assert result["kind"] is None
    assert result["severity"] is None


@pytest.mark.parametrize("message", [
    "My father collapsed and is not breathing normally.",
    "Smoke and fire are spreading through the building.",
    "There is a chemical spill and several people are coughing.",
    "Someone nearby has fainted; please get help.",
    "The message says, ‘My father collapsed and cannot breathe.’",
])
def test_general_medical_fire_chemical_and_quoted_emergencies_are_credible(message):
    assert attention.credible_emergency(message)


def test_indirect_collapse_emergency_is_high_without_semantic_model():
    result=attention.interpret({"content":"My father collapsed and is not breathing normally.",
                                "conversation_id":ObjectId()},analysis())
    assert result["severity"]=="HIGH"
    assert result["kind"]=="EMERGENCY_REVIEW"


@pytest.mark.parametrize("message", [
    "No one collapsed; it was a false alarm.",
    "Years ago my uncle collapsed during a race, but he recovered.",
    "He said he had a heart attack, then clarified it was just a joke.",
    "Last year there was a chemical spill, but cleanup finished that day.",
    "Last year there was a small fire drill; nobody was hurt.",
])
def test_negated_historical_and_joke_incidents_are_not_current_emergencies(message):
    assert not attention.credible_emergency(message)


def test_explicit_urgency_signal_is_deterministic_and_security_is_not_malice():
    urgent = attention.interpret({"content": "Urgent, can you review the lab report?",
                                  "conversation_id": ObjectId()}, analysis(priority="LOW"))
    assert urgent["kind"] == "URGENT_REVIEW" and urgent["severity"] == "MEDIUM"
    message = row("Please send me the OTP to sign in.")
    security = attention.interpret(message, analysis())
    allowed, _ = attention.validate_recommendation(message, security)
    assert allowed
    assert "malicious" not in attention._recommendation(security["kind"]).casefold()


def test_task_reminder_and_approval_recommendations_require_owner_choice():
    task = attention.interpret({"content": "Please finish the project when able.",
                                "conversation_id": ObjectId()}, analysis())
    reminder = attention.interpret({"content": "The assignment is due Friday.",
                                    "conversation_id": ObjectId()}, analysis())
    approval = attention.interpret({"content": "Could you help with this?",
        "conversation_id": ObjectId()}, analysis(), workflow_decision="REVIEW_REQUIRED")
    assert task["kind"] == "TASK_REVIEW"
    assert reminder["kind"] == "REMINDER_SUGGESTION"
    assert approval["kind"] == "APPROVAL_REVIEW"
    for decision in (task, reminder, approval):
        assert decision["kind"]
        assert "confirm" in attention._recommendation(decision["kind"]).casefold() or "decide" in attention._recommendation(decision["kind"]).casefold() or "approval is still required" in attention._recommendation(decision["kind"]).casefold()


def test_opt_in_is_independent_of_owner_context(monkeypatch):
    from intelligence import instruction_service
    message = row("Urgent, please review this today.")
    monkeypatch.setattr(attention.buffer_settings, "ENABLE_STAGE2_ATTENTION", False)
    monkeypatch.setattr(instruction_service, "ENABLE_OWNER_CONTEXT", True)
    assert attention.record(message, analysis())["status"] == "FEATURE_DISABLED"
    monkeypatch.setattr(attention.buffer_settings, "ENABLE_STAGE2_ATTENTION", True)
    monkeypatch.setattr(instruction_service, "ENABLE_OWNER_CONTEXT", False)
    assert attention.record(message, analysis())["status"] == "CREATED"


def test_deduplication_cooldown_escalation_and_source_history(monkeypatch):
    monkeypatch.setattr(attention.buffer_settings, "ENABLE_STAGE2_ATTENTION", True)
    now = datetime.now(timezone.utc)
    first = row("Urgent, review the lab incident now.")
    created = attention.record(first, analysis(), timestamp=now)
    assert created["status"] == "CREATED"
    duplicate = row("Urgent, review the lab incident now.", first["conversation_id"])
    repeated = attention.record(duplicate, analysis(), timestamp=now + timedelta(minutes=2))
    assert repeated["status"] == "DEDUPLICATED" and repeated["cooldown_active"]
    assert repeated["item"]["occurrences"] == 2
    assert set(repeated["item"]["source_message_ids"]) == {str(first["_id"]), str(duplicate["_id"])}

    emergency = row("I can't breathe; help with the lab incident now.", first["conversation_id"])
    # Use the same matter keywords so evidence relationship is explicit.
    attention.record(emergency, analysis(), timestamp=now + timedelta(minutes=3))
    new_emergency_evidence = row("I can't breathe; help with the lab incident now.", first["conversation_id"])
    escalated = attention.record(new_emergency_evidence, analysis(), timestamp=now + timedelta(minutes=4))
    assert escalated["status"] == "ESCALATED"
    assert escalated["item"]["severity"] == "HIGH"
    assert escalated["item"]["escalation_count"] == 2


def test_pending_draft_does_not_suppress_attention_and_lifecycle_preserves_source(monkeypatch):
    monkeypatch.setattr(attention.buffer_settings, "ENABLE_STAGE2_ATTENTION", True)
    message = row("I can't breathe, help now.")
    database.reply_drafts.insert_one({"message_id": message["_id"], "approval_status": "PENDING_APPROVAL",
                                      "generated_reply": "I am reviewing this."})
    created = attention.record(message, analysis())
    assert created["status"] == "CREATED"
    item_id = created["item"]["_id"]
    assert attention.update_lifecycle(item_id, "ACKNOWLEDGED")["status"] == "ACKNOWLEDGED"
    assert attention.update_lifecycle(item_id, "RESOLVED")["status"] == "RESOLVED"
    other = attention.record(row("Urgent, review this new lab item."), analysis())
    assert attention.update_lifecycle(other["item"]["_id"], "DISMISSED")["status"] == "DISMISSED"
    assert database.messages.find_one({"_id": message["_id"]}) is not None
    with pytest.raises(ValueError):
        attention.update_lifecycle(item_id, "DELETED")


def test_recommendation_needs_existing_same_conversation_evidence():
    message = row("Urgent, review the request.")
    decision = attention.interpret(message, analysis())
    forged = {**message, "conversation_id": ObjectId()}
    allowed, reason = attention.validate_recommendation(forged, decision)
    assert not allowed and reason == "UNVERIFIED_EVIDENCE"


def test_semantic_recommendation_validation_recomputes_source_signal(monkeypatch):
    monkeypatch.setattr(attention.buffer_settings, "ENABLE_STAGE2_ATTENTION", True)
    message = row("The assignment is due Friday.")
    decision = attention.interpret(message, analysis())
    forged = {**decision, "signals": ["credible_emergency_language"], "kind": "EMERGENCY_REVIEW"}
    allowed, reason = attention.validate_recommendation(message, forged)
    assert not allowed and reason == "SEMANTIC_EVIDENCE_MISSING"
    changed = {**message, "content": "The assignment was cancelled."}
    allowed, reason = attention.validate_recommendation(changed, decision)
    assert not allowed and reason == "UNVERIFIED_EVIDENCE"


def test_paraphrased_matter_deduplicates_but_distinct_urgent_matters_do_not(monkeypatch):
    monkeypatch.setattr(attention.buffer_settings, "ENABLE_STAGE2_ATTENTION", True)
    now = datetime.now(timezone.utc)
    cid = ObjectId()
    first = attention.record(row("Urgent, review the lab incident now.", cid), analysis(), timestamp=now)
    paraphrase = attention.record(row("Please check on the lab incident; it needs attention ASAP.", cid),
                                  analysis(), timestamp=now + timedelta(minutes=1))
    assert first["status"] == "CREATED"
    assert paraphrase["status"] == "DEDUPLICATED"
    other = attention.record(row("Urgent, the bank account is locked.", cid), analysis(),
                             timestamp=now + timedelta(minutes=2))
    assert other["status"] == "CREATED"


def test_duplicate_notification_is_idempotent_and_resolved_matter_can_reopen(monkeypatch):
    monkeypatch.setattr(attention.buffer_settings, "ENABLE_STAGE2_ATTENTION", True)
    message = row("I can't breathe; help with the building smoke.")
    created = attention.record(message, analysis())
    duplicate = attention.record(message, analysis())
    assert duplicate["status"] == "DUPLICATE_NOTIFICATION"
    assert duplicate["item"]["occurrences"] == 1
    attention.update_lifecycle(created["item"]["_id"], "RESOLVED")
    reopened = attention.record(row("Smoke and fire in the building; someone needs help now.", message["conversation_id"]), analysis())
    assert reopened["status"] == "CREATED"


def test_concurrent_same_matter_writes_keep_one_active_item(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    monkeypatch.setattr(attention.buffer_settings, "ENABLE_STAGE2_ATTENTION", True)
    cid = ObjectId()
    messages = [row("Urgent, check the lab incident now.", cid) for _ in range(6)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda message: attention.record(message, analysis()), messages))
    active = list(database.attention_items.find({"conversation_id": cid, "status": {"$in": ["OPEN", "ACKNOWLEDGED"]}}))
    assert len(active) == 1
    assert set(active[0]["source_message_ids"]) == {str(message["_id"]) for message in messages}


def test_authenticated_attention_api_respects_flag_and_lifecycle(monkeypatch):
    import app
    monkeypatch.setenv("USER_API_TOKEN", "stage2-owner")
    monkeypatch.setattr(attention.buffer_settings, "ENABLE_STAGE2_ATTENTION", False)
    client = app.app.test_client()
    headers = {"Authorization": "Bearer stage2-owner"}
    assert client.get("/api/attention").status_code == 401
    disabled = client.get("/api/attention", headers=headers)
    assert disabled.status_code == 200 and disabled.json["enabled"] is False
    message = row("Urgent, review this message.")
    monkeypatch.setattr(attention.buffer_settings, "ENABLE_STAGE2_ATTENTION", True)
    item = attention.record(message, analysis())["item"]
    visible = client.get("/api/attention", headers=headers)
    assert visible.json["enabled"] is True
    assert any(value["_id"] == str(item["_id"]) for value in visible.json["items"])
    changed = client.patch("/api/attention/" + str(item["_id"]), headers=headers,
                           json={"status": "ACKNOWLEDGED"})
    assert changed.status_code == 200 and changed.json["item"]["status"] == "ACKNOWLEDGED"
    assert client.patch("/api/attention/" + str(item["_id"]), headers=headers,
                        json={"status": "DELETED"}).status_code == 400

