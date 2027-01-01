from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest
from bson import ObjectId

import app
from config.database import create_indexes, database as db
from repositories.reply_draft_repository import save_draft
from services import automation as auto, reminders
from intelligence.decision_engine import evaluate_policy
from intelligence.schemas import ClassifiedBatch
from intelligence.reply_generation import ReplyDraft, validate_reply

USER = {"Authorization": "Bearer alpha-user"}
PHONE = {"X-Webhook-Token": "beta-device"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("USER_API_TOKEN", "alpha-user")
    monkeypatch.setenv("DEVICE_TOKEN", "beta-device")
    monkeypatch.setenv("ENABLE_WHATSAPP_DISPATCH", "true")
    monkeypatch.setenv("ENABLE_WHATSAPP_AUTO_DISPATCH", "false")
    create_indexes()
    db.settings.update_one({"_id": "global"}, {"$set": {**auto.DEFAULTS, "hourly_limit": 100}}, upsert=True)
    return app.app.test_client()


def prepare(client, sender="Same name", reply="Sunday", *, direction="incoming", stable_event=True,
            summary=False):
    refs = dict(recipient_reference=uuid4().hex, notification_id=uuid4().hex)
    if not stable_event:
        del refs["notification_id"]
    payload = dict(sender=sender, message="Which day?", package_name="com.whatsapp", **refs)
    if summary is not None:
        payload["is_group_summary"] = summary
    if direction is not None:
        payload["direction"] = direction
    result = client.post("/api/notification", json=payload, headers=PHONE).json
    cid = result["conversation_id"]
    key = ObjectId(result["message_id"])
    incoming = db.messages.find_one({"_id": key})
    assert incoming["record_kind"] == "notification_message"
    assert incoming["capture_provenance"]["completeness"] == "INCOMPLETE"
    if stable_event:
        assert client.post("/api/notification", json=payload, headers=PHONE).json == result
    else:
        refs["notification_id"] = incoming["notification_id"]
    profile = "/api/conversations/" + cid + "/profile"
    assert client.patch(profile, headers=USER, json=dict(user_verified=True, reply_allowed=True)).status_code == 200
    draft = save_draft(key, ObjectId(cid), reply, "human", metadata=dict(
        incoming_ids=[key], source_message_ids=[str(key)], **refs))
    assert draft["record_kind"] == "generated_draft"
    route = "/api/reply-drafts/" + str(draft["_id"])
    body = dict(approval_status="APPROVED", approved_reply=reply, version=1)
    return route, body, profile, dict(match="EXACT", notification_title=sender,
        notification_text="Which day?", capture_id=result["capture_id"], package_name="com.whatsapp",
        match_count=1, recipient_reference=refs["recipient_reference"],
        observed_recipient_reference=refs["recipient_reference"], is_group_summary=False,
        notification_target_bound=True)


def queue(client):
    route, body, profile, refs = prepare(client)
    assert client.patch(route, headers=USER, json=dict(body, version=2)).status_code == 409
    assert client.patch(route, headers=USER, json=dict(body, approved_reply="Saturday")).status_code == 409
    approved = client.patch(route, headers=USER, json=body).json
    assert client.patch(route, headers=USER, json=body).json == approved
    stored = db.reply_drafts.find_one({"dispatch_id": approved["dispatch_id"]})
    assert stored["record_kind"] == "approved_draft"
    assert [entry["kind"] for entry in stored["provenance_history"]] == ["generated_draft", "approved_draft"]
    return "/api/device/" + approved["dispatch_id"], profile, refs


def test_simulated_claim_reports_newer_capture_after_poll(client):
    path, _, exact_match = queue(client)
    dispatch_id = path.rsplit("/", 1)[-1]
    pending = "/api/device/pending"
    assert dispatch_id in {item["dispatch_id"] for item in client.get(pending, headers=PHONE).json["items"]}
    captured = client.post("/api/notification", headers=PHONE, json={
        "sender": exact_match["notification_title"], "message": exact_match["notification_text"],
        "recipient_reference": exact_match["recipient_reference"], "event_id": uuid4().hex,
        "package_name": "com.whatsapp", "is_group_summary": False, "direction": "incoming",
    })
    assert captured.status_code == 200
    assert dispatch_id not in {item["dispatch_id"] for item in client.get(pending, headers=PHONE).json["items"]}
    response = client.post(path + "/claim", headers=PHONE, json=exact_match)
    assert response.status_code == 200
    assert response.json["delivery_status"] == "CANCELLED"
    assert response.json["simulation"] is True
    assert response.json["failure_reason"] == "DRAFT_SUPERSEDED"
    assert "newer message" in response.json["failure_details"][0]["reason"]
    assert "approved_reply" not in response.json and "claim_id" not in response.json
    assert db.reply_drafts.find_one({"dispatch_id": dispatch_id})["attempts"] == 0


def test_races_and_restart(client):
    path, _, refs = queue(client)
    def claim(_):
        return app.app.test_client().post(path + "/claim", headers=PHONE, json=refs)
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(claim, range(4)))
    assert sorted(r.status_code for r in results) == [200,409,409,409]
    job = next(r.json for r in results if r.status_code == 200)
    report = dict(refs, claim_id=job["claim_id"], result="SIMULATED")
    assert client.post(path + "/report", headers=PHONE, json=dict(report, result="DISPATCHED")).status_code == 400
    assert client.post(path + "/report", headers=PHONE, json=report).json["delivery_status"] == "SIMULATED"
    simulated = db.reply_drafts.find_one({"dispatch_id": path.rsplit("/", 1)[-1]})
    assert simulated["record_kind"] == "simulated_dispatch"
    assert simulated["provenance_history"][-1]["kind"] == "simulated_dispatch"
    assert claim(None).status_code == 409
    assert not db.messages.find_one({"outgoing_verified": True})


def test_live_delivery_requires_claim_and_reports_once(client):
    auto.configure({"simulation": False})
    path, _, refs = queue(client)
    claim = client.post(path + "/claim", headers=PHONE, json=refs)
    assert claim.status_code == 200
    assert claim.json["simulation"] is False
    assert claim.json["approved_reply"] == "Sunday"
    report = dict(refs, claim_id=claim.json["claim_id"], result="ATTEMPTED")
    assert client.post(path + "/report", headers=PHONE, json=dict(report, claim_id="wrong")).status_code == 409
    assert client.post(path + "/report", headers=PHONE, json=dict(report, result="SIMULATED")).status_code == 400
    assert client.post(path + "/report", headers=PHONE, json=dict(report, result="SENT")).status_code == 400
    assert client.post(path + "/report", headers=PHONE, json=report).json["delivery_status"] == "ATTEMPTED"
    assert client.post(path + "/report", headers=PHONE, json=report).json["delivery_status"] == "ATTEMPTED"
    assert client.post(path + "/claim", headers=PHONE, json=refs).status_code == 409


def test_explicit_whatsapp_approval(client):
    route, body, _, refs = prepare(client)
    assert auto.settings()["simulation"] is True
    assert client.patch(route, headers=USER, json=dict(body, delivery_mode="WHATSAPP")).status_code == 409
    auto.configure({"simulation": False})
    result = client.patch(route, headers=USER, json=dict(body, delivery_mode="WHATSAPP"))
    assert result.status_code == 200
    job = db.reply_drafts.find_one({"dispatch_id": result.json["dispatch_id"]})
    assert job["simulation"] is False
    claim = client.post("/api/device/" + job["dispatch_id"] + "/claim", headers=PHONE, json=refs)
    assert claim.json["approved_reply"] == body["approved_reply"]
    assert claim.json["simulation"] is False


@pytest.mark.parametrize("match", ["EXACT","AMBIGUOUS","EXPIRED","MISSING"])
def test_recipient(client, match):
    path, _, refs = queue(client)
    response = client.post(path + "/claim", headers=PHONE, json=dict(refs, match=match, recipient_reference="other"))
    assert response.json["delivery_status"] == "CANCELLED"
    assert "approved_reply" not in response.json


def test_timeout_and_revoke(client):
    path, profile, refs = queue(client)
    assert client.post(path + "/claim", headers=PHONE, json=refs).status_code == 200
    key = {"dispatch_id": path.split("/")[-1]}
    db.reply_drafts.update_one(key, {"$set": {"lease_until": auto.now()-timedelta(seconds=2)}})
    auto.sweep()
    assert db.reply_drafts.find_one(key)["delivery_status"] == "UNKNOWN_DELIVERY"
    assert client.post(path + "/claim", headers=PHONE, json=refs).status_code == 409
    path, profile, refs = queue(client)
    client.patch(profile, headers=USER, json={"reply_allowed": False})
    assert client.post(path + "/claim", headers=PHONE, json=refs).status_code == 409


def test_expiration(client):
    route, body, _, refs = prepare(client)
    db.reply_drafts.update_one({"_id": ObjectId(route.split("/")[-1])},
                               {"$set": {"created_at": auto.now()-timedelta(days=2)}})
    assert client.patch(route, headers=USER, json=body).status_code == 409
    path, _, refs = queue(client)
    db.reply_drafts.update_one({"dispatch_id": path.split("/")[-1]},
                               {"$set": {"expires_at": auto.now()-timedelta(minutes=1)}})
    assert client.post(path + "/claim", headers=PHONE, json=refs).status_code == 409


def test_permissions(client):
    assert client.get("/api/dashboard", headers=PHONE).status_code == 401
    assert client.get("/api/device/pending", headers=USER).status_code == 401
    path, _, refs = queue(client)
    assert client.patch("/api/settings", headers=USER, json={"kill_switch": True}).status_code == 200
    assert client.post(path + "/claim", headers=PHONE, json=refs).status_code == 409
    assert client.patch("/api/settings", headers=PHONE, json={"simulation": False}).status_code == 401
    assert client.patch("/api/settings", headers=USER, json={"simulation": False}).status_code == 200


def test_alerts(client):
    payload = dict(title="password: privateValue", remind_at="2026-01-01T10:00:00+05:30")
    response = client.post("/api/reminders", headers=USER, json=payload)
    assert response.status_code == 201
    assert "privateValue" not in response.text and "+05:30" in response.text
    for _ in range(2):
        assert "privateValue" not in client.get("/api/alerts", headers=USER).text
    assert db.alerts.count_documents({"title": payload["title"]}) == 1


def test_tasks_and_risk(client):
    mid = db.messages.insert_one({"conversation_id": "tasks", "content": "Submit homework tomorrow"}).inserted_id
    memory = dict(conversation_id="tasks", source_message_ids=[mid], memory_type="EVENT")
    reminders.from_memory(memory)
    reminders.from_memory(memory)
    item = db.tasks.find_one({"conversation_id": "tasks"})
    assert not item["confirmed"] and "due_date" not in item
    result = ClassifiedBatch(intent="QUESTION", category="Other", formality="INFORMAL", priority="LOW", requires_reply=True)
    for content in ("Can you transfer money?", "Will you attend?", "Please send your location"):
        assert evaluate_policy(dict(message_type="TEXT", content=content), result)[0] == "NOTIFY_USER"
    assert evaluate_policy(dict(message_type="TEXT", content="OTP: 456789"), result)[0] == "IGNORE"
    assert not result.model_copy(update={"intent":"ACK"}).checked_metadata("Okay!").requires_reply
    candidate = ReplyDraft(evidence="Music starts at nine", reply="Music begins at nine.", needs_review=False)
    assert validate_reply(candidate, "When?", candidate.evidence)


def test_process_restart(client):
    import subprocess
    import sys
    from pathlib import Path
    path, _, refs = queue(client)
    claim = client.post(path + "/claim", headers=PHONE, json=refs).json
    assert claim["delivery_status"] == "CLAIMED"
    key = path.split("/")[-1]
    db.reply_drafts.update_one({"dispatch_id": key}, {"$set": {"lease_until": auto.now()-timedelta(seconds=3)}})
    script = """
from services import automation
assert automation.db.name.startswith('regression_')
automation.sweep()
"""
    subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).parents[1] / "backend", check=True)
    assert db.reply_drafts.find_one({"dispatch_id": key})["delivery_status"] == "UNKNOWN_DELIVERY"


def test_concurrent_names_and_redaction(client):
    def send(i):
        payload = dict(sender="Sam", message="OTP: 654321", recipient_reference=uuid4().hex, notification_id=uuid4().hex)
        return app.app.test_client().post("/api/notification", headers=PHONE, json=payload).json["conversation_id"]
    with ThreadPoolExecutor(4) as pool:
        ids = list(pool.map(send, range(4)))
    assert len(set(ids)) == 4
    for cid in ids:
        reply = client.get("/api/conversations/" + cid + "/messages", headers=USER)
        assert len(reply.json["items"]) == 1 and "654321" not in reply.text


def test_unavailable_ollama(client, monkeypatch):
    from intelligence.llm import SafeChat
    from services import message_analysis_service as worker
    import intelligence.workflow as graph
    unreachable = SafeChat(model="qwen3:4b", base_url="http://127.0.0.1:1",
                           client_kwargs={"timeout": 2, "trust_env": False})
    from intelligence import reply_generation
    monkeypatch.setattr(reply_generation, "llm", unreachable)
    monkeypatch.setattr(graph, "retrieve_batch_context", lambda batch: ([], []))
    cid = ObjectId()
    mid = db.messages.insert_one(dict(conversation_id=cid, content="Synthetic private question?",
                                     message_type="TEXT", received_at=auto.now())).inserted_id
    job = dict(batch_id=uuid4().hex, status="PROCESSING", attempts=1, conversation_id=cid, message_ids=[mid])
    db.analysis_batches.insert_one(job)
    worker.process_batch(job)
    result = db.analysis_batches.find_one({"batch_id": job["batch_id"]})
    assert result["status"] == "PENDING" and result["error"] in ("ConnectionError","ConnectError","ConnectTimeout")
    assert not db.reply_drafts.find_one({"message_id": mid})


def test_quiet_and_limits(client):
    path, _, refs = queue(client)
    hour = auto.now().astimezone(auto.IST).hour
    auto.configure(dict(quiet_start=hour, quiet_end=(hour+1)%24))
    assert client.post(path+"/claim", headers=PHONE, json=refs).json["delivery_status"] == "CANCELLED"
    auto.configure(dict(quiet_start=0, quiet_end=0, hourly_limit=1))
    path, _, refs = queue(client)
    db.reply_drafts.update_one({"message_id": ObjectId()}, {"$set": {"claimed_at": auto.now()}}, upsert=True)
    assert client.post(path+"/claim", headers=PHONE, json=refs).status_code == 409


def test_fallback_policy_and_paraphrase(client):
    result = ClassifiedBatch(intent="QUESTION", category="Casual", formality="INFORMAL", priority="LOW", requires_reply=True)
    message = dict(message_type="TEXT", content="Kya scene hai?", automation={"mode": "SELECTIVE_AUTO_REPLY"},
                   contact_profile=dict(relationship_type="FRIEND", user_verified=True,
                                        auto_reply_allowed=True, reply_allowed=True))
    assert evaluate_policy(message, result)[0] == "FALLBACK_REPLY_WITH_ALERT"
    candidate = ReplyDraft(evidence="Music starts at nine", reply="Music begins at ten.", needs_review=False)
    assert not validate_reply(candidate, "When?", candidate.evidence)


def test_owner_resources(client):
    for url in ("dashboard", "conversations", "assistant/sessions", "agent/activity",
                "agent/queue-status", "tasks", "settings", "dispatches", "reply-drafts"):
        response = client.get("/api/" + url, headers=USER)
        assert response.status_code == 200 and response.json["success"], url
    assert client.get("/health").json["simulation"]
    data = dict(owner="Owner", text="01/02/26, 15:30 - Owner: Welcome", name="Sample API", source="sample.txt")
    data["text"] += "\n01/02/26, 15:31 - Owner: <Media omitted>"
    preview = client.post("/api/import", json=data, headers=USER).json
    assert preview["outgoing"] == 1
    assert preview["cleaning_report"]["removed_by_category"]["media_only"] == 1
    data["confirmed"] = True
    committed = client.post("/api/import", json=data, headers=USER).json
    assert committed["inserted"] == 1
    assert committed["cleaning_report"] == preview["cleaning_report"]
    assert client.post("/api/import", json=data, headers=USER).json["duplicates"] == 1
    assert client.get("/api/conversations?limit=101", headers=USER).status_code == 400
    assert client.post("/api/tasks", json={"title":"Lab", "due_date":"tomorrow"}, headers=USER).status_code == 400


def test_unknown_report_and_revoked_claim(client):
    path, _, refs = queue(client)
    result = client.post(path+"/claim", headers=PHONE, json=refs).json
    report = dict(refs, claim_id=result["claim_id"], result="UNKNOWN_DELIVERY")
    for _ in range(2):
        assert client.post(path+"/report", headers=PHONE, json=report).json["delivery_status"] == "UNKNOWN_DELIVERY"
    assert client.post(path+"/claim", headers=PHONE, json=refs).status_code == 409
    path, profile, refs = queue(client)
    claim = client.post(path+"/claim", headers=PHONE, json=refs).json
    client.patch(profile, headers=USER, json={"user_verified":False})
    report = dict(refs, claim_id=claim["claim_id"], result="SIMULATED")
    assert client.post(path+"/report", headers=PHONE, json=report).status_code == 409
