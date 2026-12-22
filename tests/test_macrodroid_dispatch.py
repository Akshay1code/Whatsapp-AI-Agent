from test_outbox import client, prepare, USER, PHONE
from services import automation as auto
from config.database import database as db
from bson import ObjectId
from repositories.reply_draft_repository import save_draft


def test_disabled_and_allowlist(client, monkeypatch):
    route, body, _, _ = prepare(client)
    monkeypatch.delenv("ENABLE_WHATSAPP_TEST_DISPATCH")
    assert client.patch(route, headers=USER, json=dict(body, delivery_mode="WHATSAPP")).status_code == 409
    monkeypatch.setenv("ENABLE_WHATSAPP_TEST_DISPATCH", "true")
    monkeypatch.setenv("WHATSAPP_TEST_CONTACT_TITLE", "Someone else")
    assert client.patch(route, headers=USER, json=dict(body, delivery_mode="WHATSAPP")).status_code == 409


def test_exact_capture_missing_and_no_retry(client):
    route, body, _, refs = prepare(client)
    result = client.patch(route, headers=USER, json=dict(body, delivery_mode="WHATSAPP")).json
    path = "/api/device/" + result["dispatch_id"]
    pending = client.get("/api/device/pending", headers=PHONE).json["items"]
    assert any(x["notification_title"] == "Same name" and x["notification_text"] == "Which day?" for x in pending)
    claimed = client.post(path + "/claim", headers=PHONE, json=refs).json
    report = dict(refs, claim_id=claimed["claim_id"], result="NOTIFICATION_UNAVAILABLE")
    assert client.post(path + "/report", headers=PHONE, json=report).json["delivery_status"] == "NOTIFICATION_UNAVAILABLE"
    assert client.post(path + "/claim", headers=PHONE, json=refs).status_code == 409
    job = db.reply_drafts.find_one({"dispatch_id": result["dispatch_id"]})
    assert job["approved_reply"] == "Sunday"
    assert job["attempts"] == 1


def test_title_mismatch_cannot_claim(client):
    route, body, _, refs = prepare(client)
    result = client.patch(route, headers=USER, json=dict(body, delivery_mode="WHATSAPP")).json
    r = client.post("/api/device/" + result["dispatch_id"] + "/claim", headers=PHONE,
                    json=dict(refs, notification_title="Wrong"))
    assert "approved_reply" not in r.json


def test_unchanged_incoming_payload_can_be_approved(client):
    r = client.post("/api/notification", headers=PHONE,
                    json={"sender": "Same name", "message": 'Which day?\n"Please"'}).json
    cid, mid = ObjectId(r["conversation_id"]), ObjectId(r["message_id"])
    client.patch("/api/conversations/" + str(cid) + "/profile", headers=USER,
                 json={"user_verified": True, "reply_allowed": True})
    draft = save_draft(mid, cid, "Sunday", "review", metadata={"incoming_ids": [mid]})
    response = client.patch("/api/reply-drafts/" + str(draft["_id"]), headers=USER,
                            json={"version": 1, "approved_reply": "Sunday",
                                  "approval_status": "APPROVED", "delivery_mode": "WHATSAPP"})
    assert response.status_code == 200
    job = db.reply_drafts.find_one({"dispatch_id": response.json["dispatch_id"]})
    assert job["notification_text"] == 'Which day?\n"Please"'
    assert job["manual_notification_match"] is True
    assert auto.permitted(job)
