from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from bson import ObjectId

import app
from config.database import database as db
from intelligence.retrieval import context_retriever
from services import automation as auto
from test_automatic_dispatch import capture, generate
from test_outbox import PHONE, USER, client, prepare
from test_notification_snapshots import post


def approve(client, draft):
    route, body, _, _ = draft
    response = client.patch(route, headers=USER, json=body)
    assert response.status_code == 200, response.json
    return "/api/device/" + response.json["dispatch_id"]


def test_same_title_and_text_live_dispatch_requires_observed_recipient(client):
    auto.configure({"simulation": False})
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(lambda reply: prepare(app.app.test_client(), reply=reply), ["Sunday", "Monday"])
    first, second = approve(client, a), approve(client, b)
    jobs = client.get("/api/device/pending", headers=PHONE).json["items"]
    first_job, second_job = (next(j for j in jobs if p.endswith(j["dispatch_id"])) for p in (first, second))
    assert first_job["notification_title"] == second_job["notification_title"]
    assert first_job["notification_text"] == second_job["notification_text"]
    assert first_job["recipient_reference"] != second_job["recipient_reference"]
    assert first_job["requires_observed_recipient_reference"] is True
    assert all("approved_reply" not in item for item in jobs)

    wrong = dict(a[3], observed_recipient_reference=b[3]["recipient_reference"])
    assert client.post(first + "/claim", headers=PHONE, json=wrong).json["delivery_status"] == "CANCELLED"
    claim = client.post(second + "/claim", headers=PHONE, json=b[3]).json
    assert claim["delivery_status"] == "CLAIMED" and claim["approved_reply"] == "Monday"
    assert claim["capture_id"] == b[3]["capture_id"]
    assert claim["recipient_reference"] == b[3]["recipient_reference"]
    ack = {**b[3], "claim_id": claim["claim_id"], "result": "ATTEMPTED"}
    assert client.post(second + "/report", headers=PHONE, json=ack).json["delivery_status"] == "ATTEMPTED"


def test_two_different_display_names_can_both_claim(client):
    auto.configure({"simulation": False})
    for name in ["First user", "Second user"]:
        draft = prepare(client, sender=name)
        path = approve(client, draft)
        response = client.post(path + "/claim", headers=PHONE, json=draft[3]).json
        assert response["delivery_status"] == "CLAIMED" and response["notification_title"] == name


def test_live_rechecks_revocation_without_restarting(client):
    auto.configure({"simulation": False})
    draft = prepare(client)
    path = approve(client, draft)
    cid = ObjectId(draft[2].split("/")[-2])
    db.contact_profiles.update_one({"conversation_id": cid}, {"$set": {"reply_allowed": False}})
    assert all(not path.endswith(j["dispatch_id"]) for j in client.get("/api/device/pending", headers=PHONE).json["items"])
    response = client.post(path + "/claim", headers=PHONE, json=draft[3]).json
    assert response["delivery_status"] == "CANCELLED" and "approved_reply" not in response


def test_three_contact_modes_and_rate_limits_are_independent(client):
    auto.configure({"mode": "SELECTIVE_AUTO_REPLY", "simulation": True})
    refs = [uuid4().hex for _ in range(4)]
    modes = ["AUTOMATIC_REPLY", "HUMAN_APPROVAL", "DISABLED", "AUTOMATIC_REPLY"]
    for ref, mode in zip(refs, modes):
        cid = capture(client, ref)["conversation_id"]
        profile = f"/api/conversations/{cid}/profile"
        initial = client.get(profile, headers=USER).json
        assert initial["reply_mode"] == "DISABLED" and not initial["profile"]["user_verified"]
        response = client.patch(profile, headers=USER, json={
            "user_verified": True, "reply_mode": mode, "auto_reply_hourly_limit": 1,
            "preferred_language": "en", "communication_style": ref})
        assert response.status_code == 200 and response.json["reply_mode"] == mode
        assert response.json["profile"]["communication_style"] == ref
    outcomes = [generate(capture(client, ref)) for ref in refs]
    assert [job.get("approval_source") for job in outcomes] == ["AUTOMATIC", None, None, "AUTOMATIC"]
    assert all(job.get("simulation") is True for job in (outcomes[0], outcomes[3]))
    assert not generate(capture(client, refs[0])).get("dispatch_id")
    assert generate(capture(client, refs[1]))["approval_status"] == "PENDING_APPROVAL"


def test_history_and_semantic_results_are_contact_scoped(client, monkeypatch):
    first_ref, second_ref = uuid4().hex, uuid4().hex
    a = capture(client, first_ref, message="First contact only")
    b = capture(client, second_ref, message="Second contact only")
    current = capture(client, first_ref, message="Which day?")
    other = db.messages.find_one({"_id": ObjectId(b["message_id"])})
    incoming = db.messages.find_one({"_id": ObjectId(current["message_id"])})
    monkeypatch.setattr(context_retriever, "semantic_search", lambda *args, **kwargs: [other])
    history, ids = context_retriever.retrieve_context(incoming)
    assert ids == [a["message_id"]]
    assert [row["content"] for row in history] == ["First contact only"]


def test_genuine_repeats_remain_distinct_from_refreshes(client):
    ref = uuid4().hex
    event = uuid4().hex
    original = capture(client, ref, event_id=event)
    assert capture(client, ref, event_id=event) == original
    assert capture(client, ref)["capture_id"] != original["capture_id"]


def test_identical_opaque_snapshots_with_distinct_source_events_remain_review_only(client):
    ref = uuid4().hex
    cid = capture(client, ref)["conversation_id"]
    client.patch(f"/api/conversations/{cid}/profile", headers=USER, json={"user_verified": True})
    event = uuid4().hex
    first = post(client, ref, "Repeated text", "Repeated text", event_id=event)
    retry = post(client, ref, "Repeated text", "Repeated text", event_id=event, notification_timestamp="43")
    again = post(client, ref, "Repeated text", "Repeated text", event_id=uuid4().hex)
    assert retry["snapshot_status"] == "DUPLICATE" and retry["capture_id"] == first["capture_id"]
    assert again["snapshot_status"] == "REVIEW" and again["capture_id"] != first["capture_id"]
