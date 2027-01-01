import pytest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from uuid import uuid4

from bson import ObjectId
from pymongo.errors import AutoReconnect

import app
from config.database import database, create_indexes
from repositories import notification_dedup_repository
from repositories.batch_repository import claim_next_batch, create_batch
from repositories.reply_draft_repository import save_draft
from services import message_analysis_service


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("WEBHOOK_TOKEN", "beta-device")
    create_indexes()
    return app.app.test_client()


def test_android_metadata_special_characters_and_newlines_are_preserved(client):
    payload = {
        "sender": "Papa",
        "message": "3ynumi",
        "android_notification_id": "1",
        "notification_timestamp": "1798311947236",
        "package_name": "com.whatsapp",
        "notification_tag": "tag/with=special\n",
        "notification_key": "0|com.whatsapp/.MainActivity|tag/with=special\n",
    }
    response = client.post("/api/notification", json=payload,
                           headers={"X-Webhook-Token": "beta-device"})
    assert response.status_code == 200
    row = database.messages.find_one({"_id": __import__("bson").ObjectId(response.json["message_id"])})
    assert row["device_notification"] == {key: payload[key] for key in (
        "android_notification_id", "notification_timestamp", "package_name",
        "notification_tag", "notification_key")}
    assert response.json["capture_id"] == row["capture_id"]


def test_authenticated_pending_preserves_notification_key(client):
    key = "0|com.whatsapp|1|tag/with=special|10242"
    database.reply_drafts.insert_one({
        "dispatch_id": "a" * 32,
        "delivery_status": "QUEUED",
        "expires_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc) + __import__("datetime").timedelta(minutes=5),
        "notification_id": "capture-id",
        "recipient_reference": "wa:default:com.whatsapp:tag",
        "notification_title": "Papa",
        "notification_text": "3ynumi",
        "device_notification": {"notification_key": key},
        "simulation": True,
    })
    response = client.get("/api/device/pending",
                          headers={"X-Webhook-Token": "beta-device"})
    assert response.status_code == 200
    job = next(item for item in response.json["items"] if item["dispatch_id"] == "a" * 32)
    assert job["device_notification"]["notification_key"] == key


@pytest.fixture
def raw_payload(client, monkeypatch):
    monkeypatch.delenv("DEVICE_TOKEN", raising=False)
    return {"sender": f"Test Contact {uuid4().hex}", "message": "Hello",
            "android_notification_id": "1", "notification_timestamp": "1798311947236"}


def post_capture(client, payload, *, content_type="application/json"):
    return client.post("/api/notification", data=app.app.json.dumps(payload), content_type=content_type,
                       headers={"X-Webhook-Token": "beta-device"})


def test_four_string_fields_accept_plain_text_json_and_require_authentication(client, raw_payload):
    raw_payload["sender"] = "Test Contact"
    assert client.post("/api/notification", json=raw_payload).status_code == 401
    assert post_capture(client, [raw_payload], content_type="text/plain").status_code == 400
    capture = post_capture(client, raw_payload, content_type="text/plain")
    assert capture.status_code == 200
    assert post_capture(client, raw_payload).json == capture.json
    row = database.messages.find_one({"_id": ObjectId(capture.json["message_id"])})
    assert row["pending_buffer"] is True
    assert row["auto_capture_eligible"] is False
    assert row["recipient_reference"] is None
    assert row["notification_at"] == datetime(2026, 12, 26, 19, 5, 47, 236000)
    assert row["device_notification"] == {k: raw_payload[k] for k in (
        "android_notification_id", "notification_timestamp")}


def test_recent_matching_is_conversation_scoped_and_exact(client, raw_payload, monkeypatch):
    monkeypatch.setenv("NOTIFICATION_DEDUP_WINDOW_SECONDS", "30")
    def capture(**changes):
        response = post_capture(client, dict(raw_payload, **changes))
        assert response.status_code == 200
        return response.json

    first = capture()
    other = capture(sender=raw_payload["sender"] + " other")
    group_sender = "Team: " + raw_payload["sender"]
    group = capture(sender=group_sender)
    assert len({item["conversation_id"] for item in (first, other, group)}) == 3
    assert capture(sender=group_sender) == group
    assert capture(sender=raw_payload["sender"] + " other") == other
    assert capture(notification_timestamp="1798311947999") == first
    evidence = database.messages.find_one({"_id": ObjectId(first["message_id"])})["duplicate_suppression"]
    assert evidence["count"] == 1
    assert evidence["reason"] == "probable_notification_refresh"
    assert evidence["recent"][0]["notification_timestamp"] == "1798311947999"
    changed = capture(message="hello")
    assert capture(message="hello") == changed
    returned_text = capture()
    assert returned_text["capture_id"] != first["capture_id"]
    assert returned_text["conversation_id"] == first["conversation_id"]
    other_slot = capture(android_notification_id="2")
    assert len({item["capture_id"] for item in (first, changed, other_slot)}) == 3
    assert other_slot["conversation_id"] != first["conversation_id"]
    other_participant = capture(sender="Team: Another participant")
    assert other_participant["conversation_id"] == group["conversation_id"]
    assert other_participant["capture_id"] != group["capture_id"]
    assert database.messages.count_documents({"conversation_id": ObjectId(first["conversation_id"]),
                                             "pending_buffer": True}) == 3


def test_recent_capture_expires_and_same_android_slot_can_be_reused(client, raw_payload, monkeypatch):
    class Clock(datetime):
        current = datetime.now().astimezone()

        @classmethod
        def now(cls, tz=None):
            return cls.current.astimezone(tz)

    monkeypatch.setattr(app, "datetime", Clock)
    monkeypatch.delenv("NOTIFICATION_DEDUP_WINDOW_SECONDS", raising=False)
    first = post_capture(client, raw_payload).json
    Clock.current += timedelta(seconds=119.9)
    assert post_capture(client, raw_payload).json == first
    Clock.current += timedelta(seconds=0.2)
    later = post_capture(client, raw_payload)
    assert later.status_code == 200
    assert later.json["capture_id"] != first["capture_id"]


def test_concurrent_refreshes_produce_one_inbox_message(client, raw_payload):
    with ThreadPoolExecutor(max_workers=8) as pool:
        captures = list(pool.map(lambda _: post_capture(app.app.test_client(), raw_payload), range(8)))
    assert all(response.status_code == 200 for response in captures)
    assert all(response.json == captures[0].json for response in captures)
    assert database.messages.count_documents({
        "conversation_id": ObjectId(captures[0].json["conversation_id"])}) == 1
    row = database.messages.find_one({"_id": ObjectId(captures[0].json["message_id"])})
    assert row["duplicate_suppression"]["count"] == 7


def test_inbox_write_recovers_after_interrupted_acknowledgment(client, raw_payload, monkeypatch):
    insert_message = notification_dedup_repository.insert_message

    def interrupted_insert(*args, **kwargs):
        insert_message(*args, **kwargs)
        raise AutoReconnect("lost write acknowledgment")

    with monkeypatch.context() as patch:
        patch.setattr(notification_dedup_repository, "insert_message", interrupted_insert)
        assert post_capture(client, raw_payload).status_code == 503
    notification_dedup_repository.recover_pending_captures()
    receipt = post_capture(client, raw_payload)
    assert receipt.status_code == 200
    assert database.messages.count_documents({
        "conversation_id": ObjectId(receipt.json["conversation_id"]), "pending_buffer": True}) == 1


def test_worker_retry_keeps_one_batch_and_draft(client, raw_payload, monkeypatch):
    first = post_capture(client, raw_payload).json
    assert post_capture(client, raw_payload).json == first
    conversation_id = ObjectId(first["conversation_id"])
    mid = ObjectId(first["message_id"])
    other = post_capture(client, dict(raw_payload, sender=raw_payload["sender"] + " other")).json
    group = post_capture(client, dict(raw_payload, sender=f"Team {uuid4().hex}: {raw_payload['sender']}")).json
    # The shared test database can have more than one worker page pending.
    ids = [mid, ObjectId(other["message_id"]), ObjectId(group["message_id"])]
    while database.messages.count_documents({"_id": {"$in": ids}, "pending_buffer": True}):
        pending = database.messages.count_documents({"pending_buffer": True})
        message_analysis_service.recover_pending()
        assert database.messages.count_documents({"pending_buffer": True}) < pending
    buffer = database.conversation_buffers.find_one({"conversation_id": conversation_id})
    assert buffer["message_ids"] == [mid]
    batch = create_batch(buffer)
    assert create_batch(buffer)["_id"] == batch["_id"]
    for capture in (other, group):
        other_buffer = database.conversation_buffers.find_one({"conversation_id": ObjectId(capture["conversation_id"])})
        other_batch = create_batch(other_buffer)
        assert other_batch["message_ids"] == [ObjectId(capture["message_id"])]
        assert other_batch["_id"] != batch["_id"]

    def mock_analysis(messages, batch_id):
        assert [message["_id"] for message in messages] == [mid]
        save_draft(mid, conversation_id, "Synthetic reply", "Test review", batch_id=batch_id)
        return {}

    def fail_after_draft(*args):
        raise AutoReconnect("interrupted after draft write")

    monkeypatch.setattr(message_analysis_service, "run_batch", mock_analysis)
    with monkeypatch.context() as patch:
        patch.setattr(message_analysis_service, "enqueue_memory_job", fail_after_draft)
        database.analysis_batches.update_one({"_id": batch["_id"]}, {"$set": {"created_at": datetime(2000, 1, 1)}})
        failed_attempt = claim_next_batch()
        assert failed_attempt["_id"] == batch["_id"]
        message_analysis_service.process_batch(failed_attempt)
    saved = database.analysis_batches.find_one({"_id": batch["_id"]})
    assert saved["status"] == "PENDING"
    assert saved["error"] == "AutoReconnect"
    database.analysis_batches.update_one({"_id": batch["_id"]}, {"$unset": {"next_retry_at": ""}})
    retry = claim_next_batch()
    assert retry["_id"] == batch["_id"]
    message_analysis_service.process_batch(retry)
    assert database.analysis_batches.find_one({"_id": batch["_id"]})["status"] == "COMPLETED"
    assert database.analysis_batches.count_documents({"message_ids": mid}) == 1
    assert database.reply_drafts.count_documents({"batch_id": batch["batch_id"]}) == 1
    assert database.messages.find_one({"_id": mid})

    changed = post_capture(client, dict(raw_payload, message="A new message")).json
    changed_mid = ObjectId(changed["message_id"])
    new_batch = create_batch(dict(buffer, message_ids=[mid, changed_mid]))
    assert new_batch["message_ids"] == [changed_mid]
    assert database.analysis_batches.count_documents({"message_ids": mid}) == 1
