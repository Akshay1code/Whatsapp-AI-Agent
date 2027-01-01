from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from bson import ObjectId

import app
from config.database import database as db
from intelligence.schemas import ClassifiedBatch
from intelligence.workflow import approval_node, policy_node
from services import automation as auto
from test_outbox import PHONE, USER, client


def capture(client, reference, **changes):
    payload = {"sender": "Papa", "message": "Good morning, Papa!", "event_id": uuid4().hex,
               "recipient_reference": reference, "package_name": "com.whatsapp",
               "direction": "incoming", "is_group_summary": False, **changes}
    response = client.post("/api/notification", headers=PHONE, json=payload)
    assert response.status_code == 200
    return response.json


def opt_in(client, **limits):
    reference = uuid4().hex
    seed = capture(client, reference)
    profile = "/api/conversations/" + seed["conversation_id"] + "/profile"
    assert client.patch(profile, headers=USER, json={"auto_reply_allowed": True}).status_code == 409
    assert client.patch(profile, headers=USER, json={"user_verified": True, "reply_allowed": True,
                        "auto_reply_allowed": True, **limits}).status_code == 200
    auto.configure({"mode": "SELECTIVE_AUTO_REPLY", "simulation": True})
    return reference, profile


def generate(capture_result, **changes):
    mid = ObjectId(capture_result["message_id"])
    message = db.messages.find_one({"_id": mid})
    profile = db.contact_profiles.find_one({"conversation_id": message["conversation_id"]}) or {}
    state = dict(message_id=mid, conversation_id=message["conversation_id"],
                 message=dict(message, contact_profile=profile), generated_reply="Good morning! Hope your day goes well.",
                 context_requirement="NOT_REQUIRED", message_analysis=ClassifiedBatch(
                     intent="GREETING", formality="INFORMAL", priority="LOW", requires_reply=True, category="Casual"))
    state.update(policy_node(state))
    state.update(reply_strategy="PUBLIC_KNOWLEDGE", **changes)
    approval_node(state)
    return db.reply_drafts.find_one({"message_id": mid})


def claim_request(job):
    return {"match": "EXACT", "capture_id": job["capture_id"], "recipient_reference": job["recipient_reference"],
            "notification_title": job["notification_title"], "notification_text": job["notification_text"],
            "package_name": "com.whatsapp", "match_count": 1}


def test_parallel_capture_and_simulated_dispatch(client):
    ref, _ = opt_in(client)
    event = uuid4().hex

    def post(_):
        return capture(app.app.test_client(), ref, event_id=event)

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(post, range(4)))
    assert all(item == results[0] for item in results)
    UUID(results[0]["capture_id"])
    assert db.messages.count_documents({"event_id": event}) == 1
    with ThreadPoolExecutor(4) as pool:
        jobs = list(pool.map(generate, results))
    job = db.reply_drafts.find_one({"_id": jobs[0]["_id"]})
    assert job["approval_source"] == "AUTOMATIC"
    assert job["capture_id"] == results[0]["capture_id"]
    assert job["dispatch_id"] != job["capture_id"]
    path = "/api/device/" + job["dispatch_id"]
    match = claim_request(job)
    response = client.post(path + "/claim", headers=PHONE, json=match)
    assert response.json["simulation"] is True
    assert response.json["capture_id"] == match["capture_id"]
    assert response.json["approved_reply"] == job["approved_reply"]
    ack = dict(match, claim_id=response.json["claim_id"], result="SIMULATED")
    for _ in range(2):
        assert client.post(path + "/report", headers=PHONE, json=ack).json["delivery_status"] == "SIMULATED"
    assert client.post(path + "/claim", headers=PHONE, json=match).status_code == 409
    assert db.reply_drafts.find_one({"_id": job["_id"]})["attempts"] == 1


def test_snapshot_retry_and_distinct_repeated_text(client):
    ref, _ = opt_in(client)
    metadata = dict(notification_key="opaque-key", notification_timestamp="1234", android_notification_id=1)
    first = capture(client, ref, **metadata)
    assert capture(client, ref, **metadata) == first
    db.messages.update_one({"_id": ObjectId(first["message_id"])}, {"$unset": {"notification_snapshot": ""}})
    assert capture(client, ref, **metadata) == first
    later = capture(client, ref, **dict(metadata, notification_timestamp="1235"))
    assert later["capture_id"] != first["capture_id"]


def test_same_title_without_authorization_and_ambiguous_capture(client):
    ref, _ = opt_in(client)
    other_ref = uuid4().hex
    other = capture(client, other_ref)
    other_profile = "/api/conversations/" + other["conversation_id"] + "/profile"
    profile = client.patch(other_profile, headers=USER,
                           json={"user_verified": True, "reply_allowed": True}).json["profile"]
    assert profile["auto_reply_allowed"] is False
    assert generate(capture(client, other_ref))["approval_status"] == "PENDING_APPROVAL"
    result = capture(client, ref, event_id=uuid4().hex, direction="incoming", is_group_summary=False,
                     package_name="com.whatsapp", message="Hello, good morning!")
    assert generate(result, context_requirement="UNCERTAIN")["approval_status"] == "PENDING_APPROVAL"
    legacy = client.post("/api/notification", headers=PHONE, json={
        "sender": "Papa", "message": "Good evening!", "recipient_reference": ref}).json
    assert generate(legacy)["approval_status"] == "PENDING_APPROVAL"
    assert generate(capture(client, ref, message="Please transfer some money."))["approval_status"] == "PENDING_APPROVAL"


def test_outgoing_and_summary_do_not_enter_analysis(client):
    ref, _ = opt_in(client)
    assert capture(client, ref, direction="outgoing")["ignored"]
    assert capture(client, ref, is_group_summary=True)["ignored"]
    echo = capture(client, ref, sender="You")
    assert db.messages.find_one({"_id": ObjectId(echo["message_id"])})["pending_buffer"] is False


def test_cooldown_and_hourly_limit(client):
    ref, _ = opt_in(client, auto_reply_hourly_limit=2, auto_reply_cooldown_seconds=60)
    first = generate(capture(client, ref))
    assert first["approval_source"] == "AUTOMATIC"
    assert generate(capture(client, ref))["approval_status"] == "PENDING_APPROVAL"
    db.contact_profiles.update_one({"conversation_id": first["conversation_id"]},
        {"$set": {"auto_queued_at": [auto.now() - timedelta(minutes=2)]}})
    assert generate(capture(client, ref))["approval_source"] == "AUTOMATIC"
    db.contact_profiles.update_one({"conversation_id": first["conversation_id"]},
        {"$set": {"auto_queued_at": [auto.now() - timedelta(minutes=3), auto.now() - timedelta(minutes=2)]}})
    assert generate(capture(client, ref))["approval_status"] == "PENDING_APPROVAL"


@pytest.mark.parametrize("restriction", ["contact", "kill", "global_mode", "simulation", "rate"])
def test_claim_rechecks_authorization(client, restriction):
    ref, profile = opt_in(client)
    job = generate(capture(client, ref))
    if restriction == "contact":
        assert client.patch(profile, headers=USER, json={"auto_reply_allowed": False}).status_code == 200
    elif restriction == "kill":
        auto.configure({"kill_switch": True})
    elif restriction == "global_mode":
        auto.configure({"mode": "HUMAN_APPROVAL"})
    elif restriction == "simulation":
        db.reply_drafts.update_one({"_id": job["_id"]}, {"$set": {"simulation": False}})
    else:
        db.contact_profiles.update_one({"conversation_id": job["conversation_id"]},
                                      {"$set": {"auto_claimed_at": [auto.now()]}})
    response = client.post("/api/device/" + job["dispatch_id"] + "/claim", headers=PHONE, json=claim_request(job))
    assert response.status_code in (200, 409)
    assert "approved_reply" not in response.json
    assert db.reply_drafts.find_one({"_id": job["_id"]})["attempts"] == 0
