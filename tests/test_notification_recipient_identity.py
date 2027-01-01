from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

from bson import ObjectId

from config.database import database as db
from intelligence.workflow import approval_node
from repositories.batch_repository import create_batch
from repositories.notification_identity_repository import repair_legacy_notification_identities, tag_reference
from services import automation, message_analysis_service as worker
from test_outbox import PHONE, USER, client


def capture(client, tag, text, **extra):
    return client.post("/api/notification", headers=PHONE, json={
        "sender": "Synthetic contact", "message": text, "android_notification_id": "1",
        "notification_tag": tag, "notification_key": f"0|com.whatsapp|1|{tag}|10242", **extra,
    })


def test_inferred_package_survives_batch_draft_and_dispatch(client, monkeypatch):
    monkeypatch.setenv("WHATSAPP_ACCOUNT_NAMESPACE", "default")
    tag = uuid4().hex + "|with=newline\n"
    reference = tag_reference("default", "com.whatsapp", tag)
    inputs = [capture(client, tag, text).json for text in ("Which day?", "And at what time?")]
    cid = ObjectId(inputs[0]["conversation_id"])
    ids = [ObjectId(item["message_id"]) for item in inputs]
    assert inputs[1]["conversation_id"] == str(cid)
    assert client.patch(f"/api/conversations/{cid}/profile", headers=USER,
                        json={"user_verified": True, "reply_allowed": True}).status_code == 200
    worker.recover_pending()
    buffer = db.conversation_buffers.find_one({"conversation_id": cid, "status": "ACTIVE"})
    batch = create_batch(buffer)
    assert batch["message_ids"] == ids
    sources = [db.messages.find_one({"_id": mid}) for mid in ids]

    def draft(messages, batch_id):
        for message in messages:
            assert message["recipient_reference"] == reference
            assert message["device_notification"]["package_name"] == "com.whatsapp"
        approval_node(dict(message_id=ids[-1], conversation_id=cid, message=messages[-1],
                           batch_messages=messages, batch_id=batch_id, generated_reply="Sunday at noon.",
                           decision_reason="Synthetic review", message_analysis=SimpleNamespace(category="General")))
        return {"context_requirement": "NOT_REQUIRED"}

    monkeypatch.setattr(worker, "run_batch", draft)
    worker.process_batch(batch)
    saved = db.reply_drafts.find_one({"batch_id": batch["batch_id"]})
    assert saved["recipient_reference"] == reference
    result = client.patch(f"/api/reply-drafts/{saved['_id']}", headers=USER, json={
        "approval_status": "APPROVED", "approved_reply": "Sunday at noon.", "version": 1,
    })
    assert result.status_code == 200, result.json
    job = next(item for item in client.get("/api/device/pending", headers=PHONE).json["items"]
               if item["dispatch_id"] == result.json["dispatch_id"])
    assert job["package_name"] == "com.whatsapp" and job["recipient_reference"] == reference
    assert job["device_notification"]["notification_key"] == sources[-1]["device_notification"]["notification_key"]
    match = {key: job[key] for key in ("capture_id", "recipient_reference", "notification_title",
                                      "notification_text", "package_name")}
    claim = client.post(f"/api/device/{job['dispatch_id']}/claim", headers=PHONE,
                        json={**match, "match": "EXACT", "match_count": 1,
                              "observed_recipient_reference": reference})
    assert claim.json["delivery_status"] == "CLAIMED"
    report = {**match, "match": "EXACT", "match_count": 1, "claim_id": claim.json["claim_id"],
              "result": "SIMULATED"}
    for _ in range(2):
        result = client.post(f"/api/device/{job['dispatch_id']}/report", headers=PHONE, json=report)
        assert result.json["delivery_status"] == "SIMULATED"
    replay = client.post(f"/api/device/{job['dispatch_id']}/claim", headers=PHONE,
                         json={**match, "match": "EXACT", "match_count": 1})
    assert replay.status_code == 409


def test_legacy_identity_repaired_in_place_and_old_queue_cancelled(client, monkeypatch):
    monkeypatch.setenv("WHATSAPP_ACCOUNT_NAMESPACE", "default")
    tag = uuid4().hex
    canonical = tag_reference("default", "com.whatsapp", tag)
    legacy = canonical.replace(":com.whatsapp:", ":None:")
    receipt = capture(client, tag, "Hello").json
    cid, mid = ObjectId(receipt["conversation_id"]), ObjectId(receipt["message_id"])
    db.conversations.update_one({"_id": cid}, {"$set": {"conversation_name": "ref:" + legacy}})
    db.messages.update_one({"_id": mid}, {"$set": {"recipient_reference": legacy},
                                         "$unset": {"device_notification.package_name": ""}})
    dispatch = db.reply_drafts.insert_one({"conversation_id": cid, "message_id": mid,
        "recipient_reference": legacy, "approval_status": "APPROVED", "delivery_status": "QUEUED",
        "simulation": True, "dispatch_id": uuid4().hex,
        "expires_at": automation.now() + timedelta(minutes=5)}).inserted_id
    repair_legacy_notification_identities()
    repair_legacy_notification_identities()
    assert db.messages.find_one({"_id": mid})["recipient_reference"] == canonical
    assert db.reply_drafts.find_one({"_id": dispatch})["delivery_status"] == "CANCELLED"
    assert capture(client, tag, "Another message").json["conversation_id"] == str(cid)
    assert db.conversations.count_documents({"conversation_name": "ref:" + canonical}) == 1


def test_mismatched_key_does_not_supply_package(client):
    tag = uuid4().hex
    result = capture(client, tag, "Hello", notification_key="0|com.whatsapp|1|other|10242")
    assert result.status_code == 200
    assert not db.messages.find_one({"_id": ObjectId(result.json["message_id"])})["recipient_reference"]


def test_legacy_repair_keeps_conflicting_contacts_separate(client, monkeypatch):
    monkeypatch.setenv("WHATSAPP_ACCOUNT_NAMESPACE", "default")
    tag = uuid4().hex
    canonical = tag_reference("default", "com.whatsapp", tag)
    legacy = canonical.replace(":com.whatsapp:", ":None:")
    receipt = capture(client, tag, "Hello").json
    canonical_id = ObjectId(receipt["conversation_id"])
    legacy_id = db.conversations.insert_one({
        "conversation_type": "PERSONAL", "conversation_name": "ref:" + legacy,
    }).inserted_id
    db.messages.update_one({"_id": ObjectId(receipt["message_id"])},
                           {"$set": {"conversation_id": legacy_id, "recipient_reference": legacy}})
    repair_legacy_notification_identities()
    assert db.conversations.find_one({"conversation_name": "ref:" + canonical})["_id"] == canonical_id
    assert db.conversations.find_one({"conversation_name": "ref:" + legacy})["_id"] == legacy_id
