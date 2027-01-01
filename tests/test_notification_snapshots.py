import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from bson import ObjectId
import pytest

import app
from config.database import database as db
from intelligence import workflow
from intelligence.schemas import ClassifiedBatch
from repositories import buffer_repository as buffers
from repositories import notification_snapshot_repository as snapshots
from test_automatic_dispatch import claim_request, opt_in
from test_outbox import PHONE, client


def post(client, ref, lines, message, **extra):
    response = client.post("/api/notification", headers=PHONE, json={
        "sender": "Papa", "message": message, "recipient_reference": ref, "package_name": "com.whatsapp",
        "notification_key": "conversation-slot", "notification_tag": "conversation-tag",
        "notification_timestamp": "42", "android_notification_id": 1,
        "direction": "incoming", "is_group_summary": False, "notification_text_lines": lines, **extra})
    assert response.status_code == 200, response.json
    return response.json


def framed(client, ref, entries, **changes):
    return post(client, ref, json.dumps(entries), entries[-1]["text"],
                notification_text_lines_format="json-v1", **changes)


def read_captures(result):
    return [db.messages.find_one({"_id": ObjectId(row["message_id"])}) for row in result["captures"]]


def test_flattened_multiline_is_opaque_and_retries_ignore_timestamps(client):
    ref, _ = opt_in(client)
    raw = "first item\nsecond line of same item\nlatest item"
    first = post(client, ref, raw, "latest item")
    retry = post(client, ref, raw, "latest item", notification_timestamp="43")
    assert first["snapshot_status"] == "REVIEW" and retry["snapshot_status"] == "DUPLICATE"
    assert retry["captures"] == first["captures"]
    assert len(read_captures(first)) == 1 and not read_captures(first)[0]["auto_capture_eligible"]
    state = db.notification_snapshots.find_one({"conversation_id": ObjectId(first["conversation_id"])})
    assert state["raw_text_lines"] == raw


def test_append_and_repeated_entries_preserve_multiline_and_identity(client):
    ref, _ = opt_in(client)
    initial = [{"text": "previous"}]
    framed(client, ref, initial)
    text = "one message\nwith a second line"
    entries = initial + [{"text": text}, {"text": text}]
    result = framed(client, ref, entries)
    assert result["snapshot_status"] == "APPENDED"
    rows = read_captures(result)
    assert [row["content"] for row in rows] == [text, text]
    assert len({UUID(row["capture_id"]) for row in rows}) == 2
    assert all("event_id" not in row and not row["auto_capture_eligible"] for row in rows)
    assert framed(client, ref, entries)["captures"] == result["captures"]


@pytest.mark.parametrize("later", [[{"text": "two"}], [{"text": "two"}, {"text": "one"}],
                                   [{"text": "different", "event_id": "currentSourceEvent"}]])
def test_truncated_reordered_and_reset_snapshots_are_review_only(client, later):
    ref, _ = opt_in(client)
    framed(client, ref, [{"text": "one"}, {"text": "two"}])
    result = framed(client, ref, later)
    assert result["snapshot_status"] == "REVIEW"
    assert not read_captures(result)[0]["auto_capture_eligible"]


def test_same_snapshot_race_and_slot_isolation(client):
    ref, _ = opt_in(client)
    initial = [{"text": "previous"}]
    framed(client, ref, initial)
    entries = initial + [{"text": "one", "event_id": uuid4().hex}]
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: framed(app.app.test_client(), ref, entries), range(4)))
    assert sorted(r["snapshot_status"] for r in results) == ["APPENDED", "DUPLICATE", "DUPLICATE", "DUPLICATE"]
    assert all(r["captures"] == results[0]["captures"] for r in results)
    assert framed(client, ref, entries, notification_key="slot-2")["snapshot_status"] == "REVIEW"
    other, _ = opt_in(client)
    assert framed(client, other, initial)["conversation_id"] != results[0]["conversation_id"]
    outgoing = framed(client, ref, initial, direction="outgoing")
    assert outgoing["ignored"] and framed(client, ref, entries)["snapshot_status"] == "DUPLICATE"


def test_crash_after_snapshot_reservation_is_recoverable(client, monkeypatch):
    ref, _ = opt_in(client)
    original = snapshots.materialize

    def interrupt(_):
        raise RuntimeError("interrupted")

    monkeypatch.setattr(snapshots, "materialize", interrupt)
    response = client.post("/api/notification", headers=PHONE, json={
        "sender": "Papa", "message": "latest", "recipient_reference": ref, "package_name": "com.whatsapp",
        "notification_key": "conversation-slot", "notification_text_lines": "latest"})
    assert response.status_code == 500
    reserved = db.notification_snapshots.find_one({"pending.recipient_reference": ref})["pending"][0]
    monkeypatch.setattr(snapshots, "materialize", original)
    snapshots.recover_pending_snapshots()
    result = post(client, ref, "latest", "latest")
    assert result["snapshot_status"] == "DUPLICATE"
    assert result["capture_id"] == reserved["capture_id"]
    assert db.messages.count_documents({"capture_id": reserved["capture_id"]}) == 1


def test_buffer_duplicate_and_hard_deadline(monkeypatch):
    test_buffers = db.snapshot_deadline_buffers
    test_buffers.create_index([("conversation_id", 1), ("notification_key", 1)], unique=True,
                              partialFilterExpression={"status": "ACTIVE"})
    monkeypatch.setattr(buffers, "conversation_buffers_collection", test_buffers)
    cid, first, second = ObjectId(), ObjectId(), ObjectId()
    now = datetime.now(timezone.utc)
    old = now - timedelta(seconds=16)
    original = buffers.append_message(cid, first, old)
    duplicate = buffers.append_message(cid, first, now)
    assert duplicate["process_after"] == original["process_after"]
    buffers.append_message(cid, second, old + timedelta(seconds=10))
    claimed = test_buffers.find_one({"conversation_id": cid})
    assert claimed["process_after"] == original["process_after"]
    claimed = buffers.claim_flushable_buffer()
    assert claimed["conversation_id"] == cid
    assert claimed["flushing_message_ids"] == [first, second]
    assert buffers.append_message(cid, second, now)["message_ids"] == []
    third = ObjectId()
    waiting = buffers.append_message(cid, third, now)
    buffers.clear_flushed_messages(cid, [first, second])
    assert test_buffers.find_one({"conversation_id": cid, "status": "ACTIVE"})["first_message_at"] == waiting["first_message_at"]


@pytest.mark.parametrize("blocked", [False, True])
def test_framed_batch_uses_individual_safety_checks_and_one_claim(client, monkeypatch, blocked):
    ref, _ = opt_in(client)
    initial = [{"text": "previous"}]
    framed(client, ref, initial)
    entries = [*initial, {"text": "What is 2 plus 2?", "event_id": uuid4().hex},
               {"text": "What is 3 plus 3?", "event_id": uuid4().hex}]
    result = framed(client, ref, entries)
    items = read_captures(result)
    analysis = ClassifiedBatch(intent="QUESTION", requires_reply=True, category="General",
                               priority="LOW", formality="INFORMAL")
    calls = []

    def classify(context, text):
        calls.append(text)
        return analysis.model_copy(update={"uncertainty_indicators": ["uncertain"]}) if blocked and len(calls) == 2 else analysis

    from intelligence import context_requirement
    monkeypatch.setattr(context_requirement, "decide", lambda _: context_requirement.Requirement(
        decision="NOT_REQUIRED", reason="Public"))
    monkeypatch.setattr(workflow, "analyze_message", classify)
    latest = items[-1]
    profile = db.contact_profiles.find_one({"conversation_id": latest["conversation_id"]})
    state = dict(message_id=latest["_id"], conversation_id=latest["conversation_id"], message=latest,
                 batch_messages=items, contact_profile=profile, batch_id=uuid4().hex, message_analysis=analysis,
                 decision="DRAFT_REPLY", context_requirement="NOT_REQUIRED", reply_strategy="PUBLIC_KNOWLEDGE",
                 decision_reason="test policy", generated_reply="The answers are four and six.")
    workflow.approval_node(state)
    workflow.approval_node(state)
    job = db.reply_drafts.find_one({"message_id": latest["_id"]})
    assert calls[:2] == [row["content"] for row in items]
    assert job["incoming_ids"] == [row["_id"] for row in items]
    if blocked:
        assert job["approval_status"] == "PENDING_APPROVAL"
        return
    assert job["approval_source"] == "AUTOMATIC"
    path = "/api/device/" + job["dispatch_id"]
    match = claim_request(job)
    response = client.post(path + "/claim", headers=PHONE, json=match)
    assert response.json["simulation"] and response.json["capture_id"] == latest["capture_id"]
    assert client.post(path + "/claim", headers=PHONE, json=match).status_code == 409
    ack = dict(match, claim_id=response.json["claim_id"], result="SIMULATED")
    assert client.post(path + "/report", headers=PHONE, json=ack).json["delivery_status"] == "SIMULATED"

def test_fixed_windows_survive_worker_restart_and_isolate_keys(monkeypatch):
    collection = db.fixed_window_buffers
    collection.create_index([("conversation_id", 1), ("notification_key", 1)], unique=True,
                            partialFilterExpression={"status": "ACTIVE"})
    monkeypatch.setattr(buffers, "conversation_buffers_collection", collection)
    monkeypatch.setattr(buffers, "BUFFER_WINDOW_SECONDS", 15)
    first, second, third = ObjectId(), ObjectId(), ObjectId()
    cid = ObjectId()
    start = datetime.utcnow() - timedelta(seconds=16)
    buffers.append_message(cid, first, start, "one")
    buffers.append_message(cid, second, start + timedelta(seconds=14), "one")
    buffers.append_message(cid, third, start + timedelta(seconds=15), "one")
    buffers.append_message(cid, ObjectId(), start + timedelta(seconds=12), "two")
    buffers.append_message(ObjectId(), ObjectId(), start + timedelta(seconds=12), "one")
    monkeypatch.setattr(buffers, "conversation_buffers_collection", db["fixed_window_buffers"])
    with ThreadPoolExecutor(max_workers=4) as pool:
        claims = [row for row in pool.map(lambda _: buffers.claim_flushable_buffer(), range(4)) if row]
    assert len(claims) == 1
    assert claims[0]["flushing_message_ids"] == [first, second]
    assert collection.count_documents({"status": "ACTIVE"}) == 3
    assert collection.find_one({"message_ids": third})["message_ids"] == [third]
