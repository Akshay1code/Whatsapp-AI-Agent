from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import app
from bson import ObjectId
from config.database import database as db
from repositories.reply_draft_repository import save_draft
from services import automation
from test_outbox import PHONE, USER, client


def receive(client, reference, sender="Sam", group=None, participant=None, event=None):
    payload = {"sender": f"Group: {sender}" if group else sender, "message": "Which day?",
               "recipient_reference": group or reference, "event_id": event or uuid4().hex}
    if participant:
        payload["sender_reference"] = participant
    response = client.post("/api/notification", headers=PHONE, json=payload)
    assert response.status_code == 200, response.json
    return response.json


def route(cid):
    return f"/api/conversations/{cid}"


def participants(client, group):
    response = client.get(route(group) + "/participants", headers=USER)
    assert response.status_code == 200
    return response.json


def profile(client, cid):
    return client.get(route(cid) + "/profile", headers=USER).json


def test_verified_personal_contact_reused_in_group(client):
    ref = uuid4().hex
    personal = receive(client, ref)["conversation_id"]
    client.patch(route(personal) + "/profile", headers=USER,
                 json={"user_verified": True, "reply_allowed": True, "auto_reply_allowed": True,
                       "preferred_language": "en"})
    group = receive(client, ref, group=uuid4().hex, participant=ref)["conversation_id"]
    member, = participants(client, group)["participants"]
    assert member["contact_id"] == personal and member["identity_status"] == "VERIFIED"
    assert [item["_id"] for item in profile(client, personal)["associated_groups"]] == [group]
    assert profile(client, group)["profile"].get("reply_allowed") is not True
    assert profile(client, group)["profile"].get("auto_reply_allowed") is not True
    assert profile(client, personal)["profile"]["preferred_language"] == "en"


def test_group_first_reuses_one_profile_and_revokes_across_groups(client):
    ref = uuid4().hex
    groups = [receive(client, ref, group=uuid4().hex, participant=ref)["conversation_id"] for _ in range(2)]
    members = [participants(client, group)["participants"][0] for group in groups]
    assert members[0]["contact_id"] == members[1]["contact_id"]
    assert all(member["identity_status"] == "UNVERIFIED" for member in members)
    cid = members[0]["contact_id"]
    assert db.contact_profiles.count_documents({"conversation_id": ObjectId(cid)}) == 1
    verification = route(groups[0]) + "/participants/" + cid
    assert client.patch(verification, headers=PHONE, json={"user_verified": True}).status_code == 401
    assert client.patch(verification, headers=USER,
                        json={"user_verified": True, "reply_allowed": True}).status_code == 400
    assert client.patch(verification, headers=USER, json={"user_verified": True}).status_code == 200
    assert receive(client, ref, sender="Sam Renamed")["conversation_id"] == cid
    personal = profile(client, cid)
    assert personal["identity_status"] == "VERIFIED"
    assert personal["profile"].get("reply_allowed") is not True
    assert personal["profile"].get("auto_reply_allowed") is not True
    assert participants(client, groups[1])["participants"][0]["identity_status"] == "VERIFIED"
    client.patch(route(cid) + "/profile", headers=USER,
                 json={"reply_allowed": True, "preferred_language": "en"})
    assert client.patch(verification, headers=USER, json={"user_verified": False}).status_code == 200
    assert all(participants(client, group)["participants"][0]["identity_status"] == "UNVERIFIED" for group in groups)
    personal = profile(client, cid)
    assert personal["identity_status"] == "UNVERIFIED"
    assert personal["profile"]["reply_allowed"] is True
    assert personal["profile"]["preferred_language"] == "en"


def test_same_label_requires_reference_or_explicit_resolution(client):
    first, second, group_ref = (uuid4().hex for _ in range(3))
    a = receive(client, first)["conversation_id"]
    b = receive(client, second)["conversation_id"]
    client.patch(route(a) + "/profile", headers=USER, json={"user_verified": True})
    group = receive(client, first, group=group_ref, participant=first)["conversation_id"]
    receive(client, second, group=group_ref, participant=second)
    unknown = receive(client, first, group=group_ref)
    client.patch(route(group) + "/profile", headers=USER, json={"user_verified": True})
    state = participants(client, group)
    assert {m["contact_id"]: m["identity_status"] for m in state["participants"]} == {a: "VERIFIED", b: "UNVERIFIED"}
    assert [m["_id"] for m in state["unresolved"]] == [unknown["message_id"]]
    endpoint = route(group) + "/participants/resolve"
    payload = {"message_id": unknown["message_id"], "contact_id": b}
    assert client.post(endpoint, headers=USER, json=payload).json["identity_status"] == "UNVERIFIED"
    assert client.post(endpoint, headers=USER, json=payload).status_code == 200
    assert client.post(endpoint, headers=USER, json=dict(payload, contact_id=a)).status_code == 409
    assert participants(client, group)["unresolved"] == []


def test_parallel_group_notifications_reuse_profile_and_membership(client):
    ref, group_ref, event = [uuid4().hex for _ in range(3)]

    def post(_):
        return receive(app.app.test_client(), ref, group=group_ref, participant=ref, event=event)

    with ThreadPoolExecutor(4) as workers:
        results = list(workers.map(post, range(4)))
    assert len({r["message_id"] for r in results}) == 1
    group_id = results[0]["conversation_id"]
    group = participants(client, group_id)
    member, = group["participants"]
    assert member["identity_status"] == "UNVERIFIED"
    assert db.contact_profiles.count_documents({"conversation_id": ObjectId(member["contact_id"])}) == 1


def test_group_sender_can_reuse_existing_tag_derived_personal_reference(client):
    response = client.post("/api/notification", headers=PHONE, json={
        "sender": "Sam", "message": "Which day?", "package_name": "com.whatsapp", "notification_tag": uuid4().hex})
    assert response.status_code == 200
    personal = response.json
    source = db.messages.find_one({"_id": ObjectId(personal["message_id"])})
    ref = source["recipient_reference"]
    group = receive(client, ref, group=uuid4().hex, participant=ref)["conversation_id"]
    assert participants(client, group)["participants"][0]["contact_id"] == personal["conversation_id"]


def test_revocation_invalidates_a_simulated_group_dispatch(client):
    ref, group_ref = uuid4().hex, uuid4().hex
    capture = receive(client, ref, group=group_ref, participant=ref)
    group = capture["conversation_id"]
    cid = participants(client, group)["participants"][0]["contact_id"]
    client.patch(route(group) + "/profile", headers=USER,
                 json={"user_verified": True, "reply_allowed": True})
    automation.configure({"allow_groups": False, "simulation": True})
    mid = ObjectId(capture["message_id"])
    source = db.messages.find_one({"_id": mid})
    draft = save_draft(mid, ObjectId(group), "Sunday", "Review", metadata={
        "incoming_ids": [mid], "recipient_reference": group_ref, "notification_id": source["notification_id"]})
    approval = f"/api/reply-drafts/{draft['_id']}"
    payload = {"version": 1, "approval_status": "APPROVED", "approved_reply": "Sunday"}
    blocked = client.patch(approval, headers=USER, json=payload)
    assert blocked.status_code == 409
    assert "Allow permitted groups" in blocked.json["error"] and "Allow group replies" in blocked.json["error"]
    automation.configure({"allow_groups": True})
    blocked = client.patch(approval, headers=USER, json=payload)
    assert blocked.status_code == 409 and "Allow group replies" in blocked.json["error"]
    client.patch(route(group) + "/profile", headers=USER, json={"group_allowed": True})
    blocked = client.patch(approval, headers=USER, json=payload)
    assert blocked.status_code == 409 and "Verify each sender" in blocked.json["error"]
    client.patch(route(group) + "/participants/" + cid, headers=USER, json={"user_verified": True})
    approved = client.patch(approval, headers=USER, json=payload)
    assert approved.status_code == 200 and approved.json["delivery_status"] == "QUEUED"
    client.patch(route(cid) + "/profile", headers=USER, json={"user_verified": False})
    job = db.reply_drafts.find_one({"dispatch_id": approved.json["dispatch_id"]})
    assert job["delivery_status"] == "CANCELLED" and job["attempts"] == 0
