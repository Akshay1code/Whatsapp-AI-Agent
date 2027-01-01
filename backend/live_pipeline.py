"""Local-only synthetic live smoke. Exits on any failed stage."""
import os
import tempfile
from datetime import datetime, timedelta
from uuid import uuid4

if __name__ != "__main__":
    raise ImportError("Run as an isolated process")

name = "pipeline_" + uuid4().hex
os.environ.update(MONGODB_DATABASE=name, MONGODB_URI="mongodb://127.0.0.1:27017",
                  USER_API_TOKEN=uuid4().hex, DEVICE_TOKEN=uuid4().hex,
                  VECTOR_DATABASE_PATH=tempfile.mkdtemp(), HF_HUB_OFFLINE="1",
                  BUFFER_DEBOUNCE_SECONDS="0")
from app import app
from config.database import database as db, create_indexes
from bson import ObjectId
from repositories.vector_repository import upsert_message, search_vectors
from services import message_analysis_service as worker

client = app.test_client()
user = {"Authorization": "Bearer " + os.environ["USER_API_TOKEN"]}
phone = {"X-Webhook-Token": os.environ["DEVICE_TOKEN"]}


def call(method, path, headers, body=None):
    response = client.open("/api/" + path, method=method, headers=headers, json=body)
    assert response.status_code == 200, (path, response.status_code, response.json)
    return response.json


def main():
    create_indexes()
    refs = dict(recipient_reference="syntheticPerson", notification_id="notificationOne")
    received = call("POST", "notification", phone, dict(sender="Sample", message="What time does yoga begin?", **refs))
    cid = received["conversation_id"]
    call("PATCH", f"conversations/{cid}/profile", user, dict(user_verified=True, reply_allowed=True))
    row = dict(conversation_id=ObjectId(cid), received_at=datetime.utcnow()-timedelta(minutes=4),
               sender_name="Sample", content="Yoga starts at sunrise.", message_type="TEXT")
    db.messages.insert_one(row)
    upsert_message(row)
    assert search_vectors("When is yoga?", row["conversation_id"], 1)
    worker.recover_pending()
    assert worker.flush_one_buffer()
    job = worker.claim_next_batch()
    worker.process_batch(job)
    print("batch", db.analysis_batches.find_one()["status"], flush=True)
    analysis = call("GET", "messages/" + received["message_id"] + "/analysis", user)["analysis"]
    print(analysis, flush=True)
    assert str(row["_id"]) in analysis["source_message_ids"]
    drafts = call("GET", "reply-drafts", user)["drafts"]
    assert drafts, "No draft passed verification"
    draft = drafts[0]
    approved = call("PATCH", "reply-drafts/" + draft["_id"], user,
                    dict(version=draft["version"], approval_status="APPROVED", approved_reply=draft["generated_reply"]))
    key = approved["dispatch_id"]
    assert call("GET", "device/pending", phone)["items"][0]["dispatch_id"] == key
    job = call("GET", "device/pending", phone)["items"][0]
    match = {k: job[k] for k in ("capture_id", "recipient_reference", "notification_title",
                                 "notification_text", "package_name")}
    match.update(match="EXACT", match_count=1)
    claim = call("POST", f"device/{key}/claim", phone, match)
    report = call("POST", f"device/{key}/report", phone,
                  dict(match, claim_id=claim["claim_id"], result="SIMULATED"))
    assert report["delivery_status"] == "SIMULATED"
    assert not db.messages.count_documents({"direction": "outgoing"})
    print(report)


try:
    main()
finally:
    db.client.drop_database(name)
