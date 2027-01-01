from datetime import timedelta

import pytest
from bson import ObjectId

from config.database import database as db
from services import automation as auto
from test_outbox import PHONE, USER, client, prepare


def unknown_draft(client):
    route, payload, profile, match = prepare(client, direction=None, stable_event=False)
    draft = db.reply_drafts.find_one({"_id": ObjectId(route.rsplit("/", 1)[-1])})
    source = db.messages.find_one({"_id": draft["message_id"]})
    assert source.get("device_direction") is None and "event_id" not in source
    confirmation = {"incoming": True, "capture_id": match["capture_id"],
                    "recipient_reference": match["recipient_reference"]}
    return route, payload, profile, match, source, confirmation


def test_owner_confirmation_releases_one_live_claim_without_changing_capture(client):
    auto.configure({"simulation": False})
    route, payload, _, match, source, confirmation = unknown_draft(client)
    review = client.get(route + "/delivery-review", headers=USER).json
    assert review["dispatch_mode"] == "WHATSAPP" and review["block_reason"] is None
    assert review["confirmation_required"] is True and review["single_source"] is True
    assert review["capture_id"] == confirmation["capture_id"]
    assert review["recipient_reference"] == confirmation["recipient_reference"]
    assert client.get(route + "/delivery-review", headers=PHONE).status_code == 401
    blocked = client.patch(route, headers=USER, json=payload)
    assert blocked.status_code == 409 and "Confirm the incoming message" in blocked.json["error"]
    approval = {**payload, "owner_confirmation": confirmation}
    assert client.patch(route, headers=PHONE, json=approval).status_code == 401
    result = client.patch(route, headers=USER, json=approval)
    assert result.status_code == 200, result.json
    assert client.patch(route, headers=USER, json=approval).json == result.json
    dispatch_id = result.json["dispatch_id"]
    row = db.reply_drafts.find_one({"dispatch_id": dispatch_id})
    assert row["owner_confirmation"]["version"] == 1 and row["owner_confirmation"]["confirmed_at"]
    assert row["provenance_history"][-1]["kind"] == "owner_confirmed_incoming_and_recipient"
    path = "/api/device/" + dispatch_id
    pending = client.get("/api/device/pending", headers=PHONE).json["items"]
    assert any(job["dispatch_id"] == dispatch_id and job["requires_notification_target_binding"] for job in pending)
    claimed = client.post(path + "/claim", headers=PHONE, json=match).json
    assert claimed["delivery_status"] == "CLAIMED" and claimed["capture_id"] == confirmation["capture_id"]
    assert client.post(path + "/claim", headers=PHONE, json=match).status_code == 409
    assert client.post("/api/dispatches/" + dispatch_id + "/cancel", headers=USER, json={}).status_code == 409
    auto.configure({"kill_switch": True})
    ack = {key: value for key, value in match.items() if key != "notification_target_bound"}
    ack.update(claim_id=claimed["claim_id"], result="ATTEMPTED")
    for _ in range(2):
        assert client.post(path + "/report", headers=PHONE, json=ack).json["delivery_status"] == "ATTEMPTED"
    assert db.messages.find_one({"_id": source["_id"]}) == source


def test_owner_confirmation_does_not_substitute_for_missing_summary_flag(client):
    auto.configure({"simulation": False})
    route, payload, _, match = prepare(client, direction=None, stable_event=False, summary=None)
    draft = db.reply_drafts.find_one({"_id": ObjectId(route.rsplit("/", 1)[-1])})
    source = db.messages.find_one({"_id": draft["message_id"]})
    assert source["device_is_group_summary"] is None
    review = client.get(route + "/delivery-review", headers=USER).json
    assert "missing is_group_summary" in review["block_reason"]
    result = client.patch(route, headers=USER, json={**payload, "owner_confirmation": {
        "incoming": True, "capture_id": match["capture_id"], "recipient_reference": match["recipient_reference"],
    }})
    assert result.status_code == 409
    assert result.json["error"] == review["block_reason"]
    saved = db.reply_drafts.find_one({"_id": draft["_id"]})
    assert saved["approval_status"] == "PENDING_APPROVAL" and "dispatch_id" not in saved


def test_four_field_capture_stays_a_draft_in_live_mode(client):
    from repositories.reply_draft_repository import save_draft

    auto.configure({"simulation": False})
    captured = client.post("/api/notification", headers=PHONE, json={
        "sender": "Unbound contact", "message": "Hello", "android_notification_id": "1",
        "notification_timestamp": "1798311947236",
    })
    assert captured.status_code == 200
    mid = ObjectId(captured.json["message_id"])
    cid = ObjectId(captured.json["conversation_id"])
    draft = save_draft(mid, cid, "Hello again.", "Manual review", metadata={
        "incoming_ids": [mid], "notification_id": captured.json["capture_id"],
    })
    route = "/api/reply-drafts/" + str(draft["_id"])
    review = client.get(route + "/delivery-review", headers=USER).json
    assert review["dispatch_mode"] == "WHATSAPP"
    assert "no bound WhatsApp recipient" in review["block_reason"]
    result = client.patch(route, headers=USER, json={"version": 1, "approval_status": "APPROVED",
        "approved_reply": "Hello again.", "delivery_mode": "WHATSAPP"})
    assert result.status_code == 409 and result.json["error"] == review["block_reason"]
    stored = db.reply_drafts.find_one({"_id": draft["_id"]})
    assert stored["approval_status"] == "PENDING_APPROVAL" and "dispatch_id" not in stored


@pytest.mark.parametrize("field,value,status", [
    ("capture_id", "different-capture", 409), ("recipient_reference", "different-recipient", 409),
    ("incoming", 1, 400),
])
def test_confirmation_is_typed_and_capture_bound(client, field, value, status):
    auto.configure({"simulation": False})
    route, payload, _, _, _, confirmation = unknown_draft(client)
    response = client.patch(route, headers=USER, json={
        **payload, "owner_confirmation": dict(confirmation, **{field: value})})
    assert response.status_code == status


@pytest.mark.parametrize("change", ["mode", "permission", "audit", "expiry", "binding", "recipient"])
def test_claim_rechecks_owner_confirmation_and_current_authorization(client, change):
    auto.configure({"simulation": False})
    route, payload, _, match, source, confirmation = unknown_draft(client)
    result = client.patch(route, headers=USER, json={**payload, "owner_confirmation": confirmation})
    assert result.status_code == 200, result.json
    key = {"dispatch_id": result.json["dispatch_id"]}
    if change == "mode":
        auto.configure({"mode": "SELECTIVE_AUTO_REPLY"})
    elif change == "permission":
        db.contact_profiles.update_one({"conversation_id": source["conversation_id"]},
                                       {"$set": {"reply_allowed": False}})
    elif change == "audit":
        db.reply_drafts.update_one(key, {"$unset": {"owner_confirmation": ""}})
    elif change == "expiry":
        db.reply_drafts.update_one(key, {"$set": {"expires_at": auto.now() - timedelta(seconds=1)}})
    elif change == "binding":
        match.pop("notification_target_bound")
    else:
        match["observed_recipient_reference"] = "another-recipient"
    response = client.post("/api/device/" + key["dispatch_id"] + "/claim", headers=PHONE, json=match)
    assert response.status_code in (200, 409) and "approved_reply" not in response.json
    assert db.reply_drafts.find_one(key)["attempts"] == 0


@pytest.mark.parametrize("change", ["outgoing", "summary", "batch"])
def test_owner_confirmation_cannot_override_ineligible_source(client, change):
    auto.configure({"simulation": False})
    route, payload, _, _, source, confirmation = unknown_draft(client)
    if change == "batch":
        extra = dict(source, capture_id="another-capture")
        extra.pop("_id")
        mid = db.messages.insert_one(extra).inserted_id
        db.reply_drafts.update_one({"message_id": source["_id"]}, {"$push": {"incoming_ids": mid}})
    else:
        fields = {"direction": "outgoing"} if change == "outgoing" else {"device_is_group_summary": True}
        db.messages.update_one({"_id": source["_id"]}, {"$set": fields})
    assert client.patch(route, headers=USER,
                        json={**payload, "owner_confirmation": confirmation}).status_code == 409


@pytest.mark.parametrize("missing", ["direction", "event"])
def test_automatic_profile_checks_device_direction_and_source_event(client, missing):
    from test_automatic_dispatch import capture, opt_in
    ref, _ = opt_in(client)
    captured = capture(client, ref)
    source = db.messages.find_one({"_id": ObjectId(captured["message_id"])})
    field = "device_direction" if missing == "direction" else "event_id"
    db.messages.update_one({"_id": source["_id"]}, {"$unset": {field: ""}})
    draft = {"conversation_id": source["conversation_id"], "simulation": True,
             "recipient_reference": ref, "capture_id": source["capture_id"],
             "automatic_candidate": True, "incoming_ids": [source["_id"]]}
    assert auto.automatic_profile(draft, source) is None
