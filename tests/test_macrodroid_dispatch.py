import pytest
from test_outbox import client, prepare, USER, PHONE
from services import automation as auto
from config.database import database as db
from bson import ObjectId
from repositories.reply_draft_repository import save_draft


def test_live_interlock_and_verification(client, monkeypatch):
    route, body, _, _ = prepare(client)
    auto.configure({"simulation": False})
    monkeypatch.delenv("ENABLE_WHATSAPP_DISPATCH")
    assert client.patch(route, headers=USER, json=dict(body, delivery_mode="WHATSAPP")).status_code == 409
    monkeypatch.setenv("ENABLE_WHATSAPP_DISPATCH", "true")
    draft = db.reply_drafts.find_one({"_id": ObjectId(route.rsplit("/", 1)[-1])})
    db.contact_profiles.update_one({"conversation_id": draft["conversation_id"]}, {"$set": {"user_verified": False}})
    assert client.patch(route, headers=USER, json=dict(body, delivery_mode="WHATSAPP")).status_code == 409


def test_exact_capture_missing_and_no_retry(client):
    auto.configure({"simulation": False})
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


@pytest.mark.parametrize("changes", [
    {"notification_title": "Wrong"}, {"notification_text": "Which day? "},
    {"package_name": "com.whatsapp.w4b"}, {"capture_id": "wrong"},
    {"match": "MISSING", "match_count": 0}, {"match": "AMBIGUOUS", "match_count": 2},
    {"match_count": True}, {"is_group_summary": True},
    {"observed_recipient_reference": None}, {"observed_recipient_reference": "another-recipient"},
    {"notification_target_bound": None}, {"notification_target_bound": False},
    {"notification_target_bound": "true"},
])
def test_inexact_notification_cannot_claim(client, changes):
    auto.configure({"simulation": False})
    route, body, _, refs = prepare(client)
    result = client.patch(route, headers=USER, json=dict(body, delivery_mode="WHATSAPP")).json
    r = client.post("/api/device/" + result["dispatch_id"] + "/claim", headers=PHONE,
                    json=dict(refs, **changes))
    assert "approved_reply" not in r.json
    assert r.json["delivery_status"] == "CANCELLED"
    assert r.json["failure_reason"] == r.json["failure_details"][0]["code"]


def test_unbound_legacy_payload_cannot_enter_live_outbox(client):
    auto.configure({"simulation": False})
    r = client.post("/api/notification", headers=PHONE,
                    json={"sender": "Same name", "message": 'Which day?\n"Please"'}).json
    cid, mid = ObjectId(r["conversation_id"]), ObjectId(r["message_id"])
    client.patch("/api/conversations/" + str(cid) + "/profile", headers=USER,
                 json={"user_verified": True, "reply_allowed": True})
    draft = save_draft(mid, cid, "Sunday", "review", metadata={"incoming_ids": [mid]})
    response = client.patch("/api/reply-drafts/" + str(draft["_id"]), headers=USER,
                            json={"version": 1, "approved_reply": "Sunday",
                                  "approval_status": "APPROVED", "delivery_mode": "WHATSAPP"})
    assert response.status_code == 409
    assert db.reply_drafts.find_one({"_id": draft["_id"]})["approval_status"] == "PENDING_APPROVAL"
