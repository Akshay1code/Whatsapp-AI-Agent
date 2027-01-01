from datetime import timedelta

import pytest

from config.database import database as db
from services import automation as auto
from test_outbox import PHONE, USER, client, prepare


def pending_claim(client, sender="Synthetic contact"):
    auto.configure({"simulation": False})
    route, body, _, match = prepare(client, sender=sender)
    approved = client.patch(route, headers=USER, json=body)
    assert approved.status_code == 200
    dispatch_id = approved.json["dispatch_id"]
    pending = client.get("/api/device/pending", headers=PHONE).json["items"]
    assert "TITLE_TEXT" in next(job for job in pending if job["dispatch_id"] == dispatch_id)["supported_notification_target_modes"]
    match.update(notification_target_mode="TITLE_TEXT", notification_target_bound=False,
                 notification_filters_literal=True, notification_filter_match_count=1)
    return "/api/device/" + dispatch_id, dispatch_id, match


def test_title_text_claim_recheck_and_attempt_report(client):
    path, key, match = pending_claim(client)
    claim = client.post(path + "/claim", headers=PHONE, json=match).json
    assert claim["delivery_status"] == "CLAIMED" and claim["reply_authorized"] is False
    assert "approved_reply" not in claim
    match["claim_id"] = claim["claim_id"]
    report = {**match, "result": "ATTEMPTED"}
    assert client.post(path + "/report", headers=PHONE, json=report).status_code == 409
    authorized = client.post(path + "/claim", headers=PHONE, json=match).json
    assert authorized["reply_authorized"] is True and authorized["approved_reply"] == "Sunday"
    assert authorized["reply_authorization_until"] <= authorized["lease_until"]
    assert client.post(path + "/claim", headers=PHONE, json=match).status_code == 409
    for _ in range(2):
        assert client.post(path + "/report", headers=PHONE, json=report).json["delivery_status"] == "ATTEMPTED"
    job = db.reply_drafts.find_one({"dispatch_id": key})
    entry = next(item for item in job["provenance_history"] if item["kind"] == "device_claim")
    assert entry["notification_target_mode"] == "TITLE_TEXT" and entry["notification_target_bound"] is False
    assert job["attempts"] == 1


@pytest.mark.parametrize("changes,sender,code", [
    ({"notification_filter_match_count": 2}, "Synthetic contact", "TITLE_TEXT_FILTER_MATCH_COUNT_NOT_ONE"),
    ({"notification_filters_literal": False}, "Synthetic contact", "TITLE_TEXT_FILTERS_NOT_LITERAL"),
    ({}, "*", "TITLE_TEXT_FILTERS_NOT_LITERAL"),
])
def test_rejects_ambiguous_or_wildcard_targets(client, changes, sender, code):
    path, _, match = pending_claim(client, sender)
    result = client.post(path + "/claim", headers=PHONE, json={**match, **changes}).json
    assert result["failure_reason"] == code
    assert "approved_reply" not in result


@pytest.mark.parametrize("change", ["ambiguous", "recipient", "lease", "expiry", "paused", "permission"])
def test_title_text_rechecks_at_execution(client, change):
    path, key, match = pending_claim(client)
    claim = client.post(path + "/claim", headers=PHONE, json=match).json
    match["claim_id"] = claim["claim_id"]
    if change == "ambiguous":
        match["notification_filter_match_count"] = 2
    elif change == "recipient":
        match["observed_recipient_reference"] = "different"
    elif change in {"lease", "expiry"}:
        field = "lease_until" if change == "lease" else "expires_at"
        db.reply_drafts.update_one({"dispatch_id": key}, {"$set": {field: auto.now() - timedelta(seconds=1)}})
    elif change == "paused":
        auto.configure({"kill_switch": True})
    else:
        job = db.reply_drafts.find_one({"dispatch_id": key})
        db.contact_profiles.update_one({"conversation_id": job["conversation_id"]},
                                       {"$set": {"reply_allowed": False}})
    refused = client.post(path + "/claim", headers=PHONE, json=match)
    assert refused.status_code == 409 and "approved_reply" not in refused.json
