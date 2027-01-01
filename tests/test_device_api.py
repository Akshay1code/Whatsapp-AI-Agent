import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from bson import ObjectId

import app
from config.database import database as db
from repositories.reply_draft_repository import save_draft
from services import automation as auto, device
from test_outbox import PHONE, USER, client


def sample(text="Which day"):
    row = dict(title="Synthetic", text=text, id=1, tag=uuid4().hex, key=uuid4().hex,
               packageName="com.whatsapp", postTime=int(time.time()*1000), isGroupSummary=False,
               actions=[dict(semanticAction=1, remoteInputs=[dict(allowFreeFormInput=True)])])
    trigger = dict(title=row["title"], text=text, timestamp=row["postTime"],
                   package_name=row["packageName"], notification_id="1", direction="incoming")
    return dict(trigger=trigger, active_notifications=[row])


def post(client, data, route="/api/notification"):
    return client.post(route, json=data, headers=PHONE)


def test_capture(client):
    data = sample("  नमस्ते 🌻\nLine two  ")
    row = data["active_notifications"][0]
    data["active_notifications"].append(dict(row, title="Other"))
    with ThreadPoolExecutor(3) as pool:
        ids = list(pool.map(lambda _: post(app.app.test_client(), data).json["message_id"], range(3)))
    assert len(set(ids)) == 1
    message = db.messages.find_one({"_id": ObjectId(ids[0])})
    assert message["notification_text"] == row["text"]
    assert message["device_notification"]["notification_tag"] == row["tag"]
    data["active_notifications"].append(dict(row, tag="other"))
    assert post(client, data).json["ignored"]


def queue(client, live=True, text="Which day", key_suffix=None, *, data=None):
    auto.configure({"simulation": not live})
    data = data or sample(text)
    if key_suffix is not None:
        row = data["active_notifications"][0]
        row["key"] = f"0|com.whatsapp|{row['id']}|{row['tag']}|{key_suffix}"
    result = post(client, data).json
    cid, mid = result["conversation_id"], ObjectId(result["message_id"])
    message = db.messages.find_one({"_id": mid})
    assert client.patch("/api/conversations/"+cid+"/profile", headers=USER,
                        json=dict(user_verified=True, reply_allowed=True)).status_code == 200
    draft = save_draft(mid, ObjectId(cid), "Sunday", "human", metadata=dict(
        incoming_ids=[mid], source_message_ids=[str(mid)], recipient_reference=message["recipient_reference"],
        notification_id=message["notification_id"]))
    approved = client.patch("/api/reply-drafts/"+str(draft["_id"]), headers=USER,
                            json=dict(approval_status="APPROVED", approved_reply="Sunday", version=1))
    assert approved.status_code == 200, approved.json
    return dict(active_notifications=data["active_notifications"], live=live,
                snapshot_at_ms=int(time.time()*1000))


DISPATCH = "/api/device/dispatch"
ACK = "/api/device/ack"


def update_capture(data, **changes):
    row = dict(data["active_notifications"][0], **changes)
    trigger = dict(data["trigger"], title=row["title"], text=row["text"], timestamp=row["postTime"])
    return dict(trigger=trigger, active_notifications=[row])


def test_consecutive_live_replies_after_same_slot_refresh(client, monkeypatch):
    monkeypatch.setenv("ENABLE_MACRODROID_TITLE_TEXT_REGEX", "true")
    capture = sample()
    start = capture["trigger"]["timestamp"]
    for index in range(5):
        capture = update_capture(capture, text=f"Question {index}?", postTime=start + index * 3)
        poll = queue(client, data=capture)
        original = capture["active_notifications"][0]
        echo = update_capture(capture, title="You", text="Previous reply", postTime=original["postTime"] + 1)
        echo["trigger"]["direction"] = "outgoing"
        assert post(client, echo).json["ignored"]
        assert not post(client, dict(poll, active_notifications=echo["active_notifications"]), DISPATCH).json["execute"]
        refresh = update_capture(capture, id="1", postTime=str(original["postTime"] + 2))
        assert post(client, refresh).json["capture_id"] == post(client, capture).json["capture_id"]
        plan = post(client, dict(poll, active_notifications=refresh["active_notifications"],
                                 snapshot_at_ms=int(time.time()*1000)), DISPATCH).json
        assert plan["execute"] and plan["target_key"] == original["key"]
        assert plan["target_text"] == device.exact_java_regex(original["text"])
        ack = {field: plan[field] for field in ("dispatch_id", "claim_id")}
        assert post(client, dict(ack, result="ATTEMPTED"), ACK).json["delivery_status"] == "ATTEMPTED"
        job = db.reply_drafts.find_one({"dispatch_id": plan["dispatch_id"]})
        assert job["device_notification"]["notification_timestamp"] == original["postTime"]
        assert post(client, poll, DISPATCH).json["reason"] == "NO_PENDING_DISPATCH"


@pytest.mark.parametrize("capture_first", [False, True])
def test_changed_content_retires_old_approval_and_requires_new_approval(client, caplog, capture_first):
    capture = sample("Original question")
    poll = queue(client, data=capture)
    updated = update_capture(capture, text="Different question", postTime=capture["trigger"]["timestamp"] + 1)
    receipt = post(client, updated).json if capture_first else None
    new_poll = dict(poll, active_notifications=updated["active_notifications"])
    assert not post(client, new_poll, DISPATCH).json["execute"]
    job = db.reply_drafts.find_one({"device_notification.notification_key": capture["active_notifications"][0]["key"]})
    assert job["delivery_status"] == "CANCELLED" and job["attempts"] == 0
    assert job["failure_reason"] == ("DRAFT_SUPERSEDED" if capture_first else "TARGET_CONTENT_CHANGED")
    if not capture_first:
        assert "fields=['notification_text']" in caplog.text
        receipt = post(client, updated).json
    assert "Different question" not in caplog.text
    assert db.messages.find_one({"_id": ObjectId(receipt["message_id"])})["pending_buffer"]
    assert post(client, new_poll, DISPATCH).json["reason"] == "NO_PENDING_DISPATCH"
    assert post(client, queue(client, data=updated), DISPATCH).json["execute"]


def test_same_text_different_recipient_cannot_use_refresh(client, caplog):
    capture = sample()
    poll = queue(client, data=capture)
    original = capture["active_notifications"][0]
    other = dict(original, key=uuid4().hex, tag=uuid4().hex, postTime=original["postTime"] + 1)
    assert not post(client, dict(poll, active_notifications=[other]), DISPATCH).json["execute"]
    assert "fields=['notification_key', 'notification_tag']" in caplog.text
    assert other["tag"] not in caplog.text and other["key"] not in caplog.text
    older = dict(original, postTime=original["postTime"] - 1)
    assert not post(client, dict(poll, active_notifications=[older]), DISPATCH).json["execute"]
    assert "OLDER_NOTIFICATION_VERSION" in caplog.text
    assert post(client, poll, DISPATCH).json["execute"]


def test_invalid_stored_binding_is_removed_from_queue(client, caplog):
    poll = queue(client)
    row = poll["active_notifications"][0]
    query = {"device_notification.notification_key": row["key"]}
    db.reply_drafts.update_one(query, {"$unset": {"device_notification.notification_timestamp": ""}})
    assert post(client, poll, DISPATCH).json["reason"] == "NO_SAFE_TARGET"
    job = db.reply_drafts.find_one(query)
    assert job["delivery_status"] == "CANCELLED" and job["attempts"] == 0
    assert job["failure_details"] == [
        {"code": "INVALID_APPROVED_METADATA", "fields": ["notification_timestamp"]}
    ]
    assert "fields=['notification_timestamp']" in caplog.text
    assert post(client, poll, DISPATCH).json["reason"] == "NO_PENDING_DISPATCH"


def stopped(reason, simulation=True, dispatch_id="", claim_id=""):
    return {"success": True, "execute": False, "simulation": simulation, "reason": reason,
            "dispatch_id": dispatch_id, "claim_id": claim_id}


@pytest.mark.parametrize("age_ms,expected", [
    (-1001, False), (-1000, True), (-322, True), (-306, True), (-1, True),
    (0, True), (1, True), (3000, True), (3001, False),
])
def test_freshness_boundaries(monkeypatch, age_ms, expected):
    now_ms = 1_798_311_950_000
    monkeypatch.setattr(device.time, "time_ns", lambda: now_ms * 1_000_000)
    monkeypatch.setattr(device, "SNAPSHOT_FUTURE_TOLERANCE_MS", 1000)
    assert device.fresh(now_ms - age_ms) is expected


def test_configured_future_tolerance(client, monkeypatch):
    data = queue(client, live=False)
    now_ms = data["snapshot_at_ms"]
    monkeypatch.setattr(device.time, "time_ns", lambda: now_ms * 1_000_000)
    monkeypatch.setattr(device, "SNAPSHOT_FUTURE_TOLERANCE_MS", 250)
    assert post(client, dict(data, snapshot_at_ms=now_ms + 251), DISPATCH).json == stopped("STALE_SNAPSHOT")
    assert post(client, dict(data, snapshot_at_ms=now_ms + 250), DISPATCH).json["reason"] == "SIMULATED"


@pytest.mark.parametrize("after_authorization", [False, True])
def test_live_recheck_preserves_stale_limit(client, monkeypatch, after_authorization):
    data = queue(client)
    # The initial snapshot appears to be 322 ms ahead of the server.
    server_ms = data["snapshot_at_ms"] - 322
    monkeypatch.setattr(device.time, "time_ns", lambda: server_ms * 1_000_000)
    monkeypatch.setattr(device, "SNAPSHOT_FUTURE_TOLERANCE_MS", 1000)
    transition = auto.transition

    def delayed_transition(*args, **kwargs):
        nonlocal server_ms
        job = transition(*args, **kwargs)
        if bool(job.get("reply_authorized_at")) == after_authorization:
            server_ms = data["snapshot_at_ms"] + 3001
        return job

    monkeypatch.setattr(auto, "transition", delayed_transition)
    assert post(client, data, DISPATCH).json == stopped("RECHECK_FAILED", simulation=False)
    assert post(client, data, DISPATCH).json == stopped("NO_PENDING_DISPATCH", simulation=False)


def test_stopped_schema_and_diagnostics(client, caplog):
    data = queue(client, live=False)
    row = data["active_notifications"][0]
    summary = dict(row, isGroupSummary=True, actions=[], key=uuid4().hex)
    for rows, diagnosis in (
        ([], "NO_LITERAL_MATCH"),
        ([row, summary, dict(row, title="Unrelated")], "AMBIGUOUS_LITERAL_MATCH"),
        ([dict(row, key=uuid4().hex)], "CHANGED_TARGET_METADATA"),
    ):
        response = post(client, dict(data, active_notifications=rows), DISPATCH)
        assert response.status_code == 200
        assert response.json == stopped("NO_SAFE_TARGET")
        assert diagnosis in caplog.text
    for stamp in (0, data["snapshot_at_ms"] + 60_000):
        assert post(client, dict(data, snapshot_at_ms=stamp), DISPATCH).json == stopped("STALE_SNAPSHOT")
    assert "age_ms=" in caplog.text
    assert "fields=['notification_key']" in caplog.text
    assert "notifications_received=3 literal_matches=2" in caplog.text
    assert ("'is_group_summary': False, 'has_reply_action': True, 'reply_action_evidence': 'VERIFIED_FREE_FORM', "
            "'exact_literal_match': True, 'recipient_reference_matches': True, "
            "'notification_metadata_matches': True") in caplog.text
    assert ("'is_group_summary': True, 'has_reply_action': False, 'reply_action_evidence': None, "
            "'exact_literal_match': True, 'recipient_reference_matches': True, "
            "'notification_metadata_matches': False") in caplog.text
    for value in (row["title"], row["text"], row["key"], row["tag"], summary["key"]):
        assert value not in caplog.text
    plan = post(client, data, DISPATCH).json
    assert plan["dispatch_id"] and plan["claim_id"]
    assert plan == stopped("SIMULATED", dispatch_id=plan["dispatch_id"], claim_id=plan["claim_id"])
    assert post(client, data, DISPATCH).json == stopped("NO_PENDING_DISPATCH")


@pytest.mark.parametrize("live", [False, True], ids=["simulation", "live"])
@pytest.mark.parametrize("actions,rejection", [
    (None, "MISSING_ACTION_METADATA"),
    ([], "MISSING_ACTION_METADATA"),
    ([{"title": "Reply"}], "NO_FREE_FORM_REPLY_ACTION"),
    ([{"semanticAction": "1", "remoteInputs": [{"allowFreeFormInput": True}]}],
     "NO_FREE_FORM_REPLY_ACTION"),
    ([{"semanticAction": 1, "remoteInputs": [{"allowFreeFormInput": "true"}]}],
     "NO_FREE_FORM_REPLY_ACTION"),
])
def test_native_reply_evidence_is_required_only_for_live(client, caplog, live, actions, rejection):
    data = queue(client, live=live)
    row = data["active_notifications"][0]
    if actions is None:
        del row["actions"]
    else:
        row["actions"] = actions
    job_query = {"device_notification.notification_tag": row["tag"]}

    response = post(client, data, DISPATCH)
    assert response.status_code == 200
    plan = response.json
    job = auto.drafts.find_one(job_query)
    assert "reply_authorized_at" not in job
    if live:
        assert plan == stopped("NO_SAFE_TARGET", simulation=False)
        assert rejection in caplog.text
        assert job["delivery_status"] == "QUEUED"
    else:
        assert plan == stopped("SIMULATED", dispatch_id=job["dispatch_id"], claim_id=job["claim_id"])
        assert job["delivery_status"] == "CLAIMED"
        assert post(client, data, DISPATCH).json == stopped("NO_PENDING_DISPATCH")
        ack = {"dispatch_id": plan["dispatch_id"], "claim_id": plan["claim_id"], "result": "SIMULATED"}
        assert post(client, ack, ACK).json == {"success": True, "delivery_status": "SIMULATED"}


@pytest.mark.parametrize("text", ["Which day?", "What does * mean?", "What does [item] mean?",
                                  "Which path uses a backslash \\ here"])
def test_live_native_filters_still_block_pattern_characters(client, caplog, text):
    data = queue(client, text=text)
    before = db.reply_drafts.find_one({"device_notification.notification_tag": data["active_notifications"][0]["tag"]})
    assert post(client, data, DISPATCH).json == stopped("NO_SAFE_TARGET", simulation=False)
    assert "UNSAFE_LITERAL_FILTER" in caplog.text and text not in caplog.text
    assert "outcome=UNSUPPORTED_WILDCARD" in caplog.text
    after = db.reply_drafts.find_one({"_id": before["_id"]})
    assert after["delivery_status"] == "QUEUED" and after["attempts"] == 0
    assert "reply_authorized_at" not in after
    assert after == before


@pytest.mark.parametrize("title,text,expected", [
    ("Synthetic", "Can you help?", device.LiteralFilterOutcome.UNSUPPORTED_WILDCARD),
    ("Synthetic?", "Hello", device.LiteralFilterOutcome.UNSUPPORTED_WILDCARD),
    ("Synthetic", r"Can you help\?", device.LiteralFilterOutcome.UNSUPPORTED_WILDCARD),
    ("", "Hello", device.LiteralFilterOutcome.INVALID_FILTER),
    ("Synthetic", None, device.LiteralFilterOutcome.INVALID_FILTER),
    ("Synthetic", " \t\n", device.LiteralFilterOutcome.INVALID_FILTER),
    ("Synthetic", "Hello\x00", device.LiteralFilterOutcome.INVALID_FILTER),
    ("Synthetic", "Hello 🌻\nSee you soon.", device.LiteralFilterOutcome.SAFE_LITERAL),
])
def test_literal_filter_outcomes(title, text, expected):
    result = device.validate_literal_filters(title, text)
    assert result.outcome is expected
    assert result.expressions == ((title, text) if expected is device.LiteralFilterOutcome.SAFE_LITERAL else None)


@pytest.mark.parametrize("text,quoted", [
    ("Hello what do u mean by KYC?", "Hello what do u mean by KYC?"),
    ("Check * and [x]", "Check * and [x]"),
    (r"Path C:\example\E.*[x]", r"Path C:\example\E\\E\Q.*[x]"),
    ("Hello 🌻\nSee you soon.", "Hello 🌻\nSee you soon."),
    ("*", "*"),
])
def test_live_regex_plan_preserves_exact_match_evidence(client, monkeypatch, text, quoted):
    monkeypatch.setenv("ENABLE_MACRODROID_TITLE_TEXT_REGEX", "true")
    data = queue(client, text=text, key_suffix="10123")
    row = data["active_notifications"][0]
    plan = post(client, data, DISPATCH).json
    assert plan["execute"] is True
    assert plan["target_title"] == r"(?-ix:\A\QSynthetic\E\z)"
    assert plan["target_text"] == r"(?-ix:\A\Q" + quoted + r"\E\z)"
    assert plan["target_key"] == row["key"] and plan["reply"] == "Sunday"
    job = db.reply_drafts.find_one({"dispatch_id": plan["dispatch_id"]})
    assert job["notification_title"] == row["title"] and job["notification_text"] == text
    assert job["approved_reply"] == plan["reply"] and job["attempts"] == 1


@pytest.mark.parametrize("text", ["Which day", "Hello 🌻", "Hello 🌻\nSee you soon."])
def test_live_plan_preserves_literal_text_and_verified_key(client, text):
    data = queue(client, text=text, key_suffix="10123")
    plan = post(client, data, DISPATCH).json
    assert plan["execute"] is True
    row = data["active_notifications"][0]
    assert plan["target_key"] == row["key"]
    assert plan["target_title"] == row["title"] and plan["target_text"] == text
    assert plan["reply"] == "Sunday"


@pytest.mark.parametrize("case", ["non_uid_number", "configured_secret", "sensitive_tag", "sensitive_title"])
def test_live_plan_redaction_still_blocks_sensitive_values(client, caplog, monkeypatch, case):
    data = queue(client, key_suffix="1234" if case == "non_uid_number" else "10123")
    row = data["active_notifications"][0]
    if case == "configured_secret":
        monkeypatch.setenv("WEBHOOK_TOKEN", "10123")
    elif case in ("sensitive_tag", "sensitive_title"):
        if case == "sensitive_tag":
            # Keep the Android key and tag consistent, including realistic address-like tags.
            row["tag"] = "private@example.com"
            row["key"] = f"0|com.whatsapp|{row['id']}|{row['tag']}|10123"
        else:
            row["title"] = "Private token"
        # Test plan serialization separately from capture, approval and matching.
        from api import clean
        assert device.plan_requires_redaction(
            dict(target_key=device.plan_target_key(row), target_title=row["title"]),
            clean, stage="plan",
        )
        assert "private@example.com" not in caplog.text and "Private token" not in caplog.text
        return
    assert post(client, data, DISPATCH).json == stopped("NO_SAFE_TARGET", simulation=False)
    job = db.reply_drafts.find_one({"device_notification.notification_tag": row["tag"]})
    assert job["delivery_status"] == "QUEUED" and job["attempts"] == 0
    assert "fields=['target_key']" in caplog.text
    assert row["key"] not in caplog.text


@pytest.mark.parametrize("summary_first", [True, False])
def test_live_title_text_collision_with_non_actionable_summary(client, monkeypatch, caplog, summary_first):
    monkeypatch.delenv("ENABLE_MACRODROID_SUMMARY_COLLISION", raising=False)
    monkeypatch.setenv("ENABLE_MACRODROID_TITLE_TEXT_REPLY_LABEL", "true")
    data = queue(client, text="Hello", key_suffix="10123")
    child = dict(data["active_notifications"][0], actions=["Reply"])
    summary = dict(child, isGroupSummary=True, actions=[], id=2, tag="summary",
                   key="0|com.whatsapp|2|summary|10123")
    rows = [summary, child] if summary_first else [child, summary]

    def unexpected_transition(*args, **kwargs):
        pytest.fail("An ambiguous snapshot must never reach a dispatch transition")

    monkeypatch.setattr(auto, "transition", unexpected_transition)
    response = post(client, dict(data, active_notifications=rows), DISPATCH)
    assert response.json == stopped("NO_SAFE_TARGET", simulation=False)
    assert "reason=AMBIGUOUS_LITERAL_MATCH notifications_received=2 literal_matches=2" in caplog.text
    assert ("'is_group_summary': True, 'has_reply_action': False, 'reply_action_evidence': None, "
            "'exact_literal_match': True, 'recipient_reference_matches': False, "
            "'notification_metadata_matches': False") in caplog.text
    assert ("'is_group_summary': False, 'has_reply_action': True, "
            "'reply_action_evidence': 'MACRODROID_REPLY_LABEL', 'exact_literal_match': True, "
            "'recipient_reference_matches': True, 'notification_metadata_matches': True") in caplog.text
    job = db.reply_drafts.find_one({"device_notification.notification_tag": child["tag"]})
    assert job["delivery_status"] == "QUEUED" and job["attempts"] == 0
    assert "reply_authorized_at" not in job


@pytest.mark.parametrize("summary_first", [True, False])
def test_live_opt_in_accepts_actionless_summary_collision(client, monkeypatch, summary_first):
    monkeypatch.setenv("ENABLE_MACRODROID_SUMMARY_COLLISION", "true")
    monkeypatch.setenv("ENABLE_MACRODROID_TITLE_TEXT_REPLY_LABEL", "true")
    data = queue(client, text="Hello", key_suffix="10123")
    child = dict(data["active_notifications"][0], actions=["Reply", "Mark as read", "Mute"])
    summary = dict(child, isGroupSummary=True, actions=[], tag="", key="0|com.whatsapp|1|null|10123")
    rows = [summary, child] if summary_first else [child, summary]
    snapshot = dict(data, active_notifications=rows)

    plan = post(client, snapshot, DISPATCH).json
    assert plan["execute"] is True
    assert plan["target_key"] == child["key"]
    job = db.reply_drafts.find_one({"dispatch_id": plan["dispatch_id"]})
    assert job["claim_id"] == plan["claim_id"] and job["attempts"] == 1
    assert job["reply_authorized_at"] < job["reply_authorization_until"] <= job["lease_until"]
    assert post(client, snapshot, DISPATCH).json["execute"] is False
    assert db.reply_drafts.find_one({"_id": job["_id"]})["attempts"] == 1


@pytest.mark.parametrize("case,reason", [
    ("multiple_individuals", "AMBIGUOUS_LITERAL_MATCH"),
    ("only_summaries", "AMBIGUOUS_LITERAL_MATCH"),
    ("unknown_summary", "AMBIGUOUS_LITERAL_MATCH"),
    ("missing_summary_actions", "AMBIGUOUS_LITERAL_MATCH"),
    ("summary_reply", "AMBIGUOUS_LITERAL_MATCH"),
    ("summary_unknown_action", "AMBIGUOUS_LITERAL_MATCH"),
    ("missing_individual_reply", "NO_FREE_FORM_REPLY_ACTION"),
    ("reply_label_disabled", "NO_FREE_FORM_REPLY_ACTION"),
    ("changed_metadata", "CHANGED_TARGET_METADATA"),
    ("wrong_recipient", "RECIPIENT_MISMATCH"),
    ("unsafe_literal", "UNSAFE_LITERAL_FILTER"),
    ("simulation", "AMBIGUOUS_LITERAL_MATCH"),
])
def test_opt_in_still_rejects_unsafe_collisions(client, monkeypatch, caplog, request, case, reason):
    monkeypatch.setenv("ENABLE_MACRODROID_SUMMARY_COLLISION", "true")
    monkeypatch.setenv("ENABLE_MACRODROID_TITLE_TEXT_REPLY_LABEL", "true")
    live = case != "simulation"
    data = queue(client, live=live, text="Hello?" if case == "unsafe_literal" else "Hello")
    child = dict(data["active_notifications"][0], actions=["Reply"])
    job_query = {"device_notification.notification_tag": child["tag"]}
    request.addfinalizer(lambda: db.reply_drafts.delete_one(job_query))
    summary = dict(child, isGroupSummary=True, actions=[], tag="", key="summary")
    if case == "multiple_individuals":
        summary = dict(child, key="other individual", tag="different recipient")
    elif case == "only_summaries":
        child.update(isGroupSummary=True, actions=[])
    elif case == "unknown_summary":
        del summary["isGroupSummary"]
    elif case == "missing_summary_actions":
        del summary["actions"]
    elif case == "summary_reply":
        summary["actions"] = ["Reply"]
    elif case == "summary_unknown_action":
        summary["actions"] = ["Unknown action"]
    elif case == "missing_individual_reply":
        child["actions"] = ["Mute"]
    elif case == "reply_label_disabled":
        monkeypatch.delenv("ENABLE_MACRODROID_TITLE_TEXT_REPLY_LABEL")
    elif case == "changed_metadata":
        child["id"] += 1
    elif case == "wrong_recipient":
        # Isolate the matcher from the earlier policy gate for this corrupted job.
        db.reply_drafts.update_one(job_query, {"$set": {"recipient_reference": "wrong"}})
        monkeypatch.setattr(auto, "device_offer_rejection", lambda job: None)

    response = post(client, dict(data, active_notifications=[summary, child]), DISPATCH)
    assert response.json == stopped("NO_SAFE_TARGET", simulation=not live)
    assert reason in caplog.text
    job = db.reply_drafts.find_one(job_query)
    assert job["delivery_status"] == "QUEUED" and job["attempts"] == 0
    assert "reply_authorized_at" not in job


def test_title_text_reply_label_requires_opt_in_and_keeps_live_checks(client, monkeypatch, caplog):
    monkeypatch.delenv("ENABLE_MACRODROID_TITLE_TEXT_REPLY_LABEL", raising=False)
    data = queue(client, text="Hello")
    row = data["active_notifications"][0]
    row["actions"] = ["Reply", "Mark as read"]
    job_query = {"device_notification.notification_tag": row["tag"]}
    job = db.reply_drafts.find_one(job_query)
    assert post(client, data, DISPATCH).json == stopped("NO_SAFE_TARGET", simulation=False)
    assert "NO_FREE_FORM_REPLY_ACTION" in caplog.text

    monkeypatch.setenv("ENABLE_MACRODROID_TITLE_TEXT_REPLY_LABEL", "true")
    for rows in ([row, dict(row, isGroupSummary=True)], [dict(row, key="different")],
                 [dict(row, text="hello")], [dict(row, isGroupSummary=True)]):
        assert post(client, dict(data, active_notifications=rows), DISPATCH).json["execute"] is False
    assert post(client, dict(data, snapshot_at_ms=0), DISPATCH).json["reason"] == "STALE_SNAPSHOT"

    profile_query = {"conversation_id": job["conversation_id"]}
    db.contact_profiles.update_one(profile_query, {"$set": {"user_verified": False}})
    assert post(client, data, DISPATCH).json["execute"] is False
    db.contact_profiles.update_one(profile_query, {"$set": {"user_verified": True}})

    # The same matching tray cannot authorize an automatic candidate.
    db.reply_drafts.update_one(job_query, {"$set": {"approval_source": "AUTOMATIC"}})
    assert post(client, data, DISPATCH).json["execute"] is False
    db.reply_drafts.update_one(job_query, {"$set": {"approval_source": "HUMAN"}})
    assert db.reply_drafts.find_one(job_query)["attempts"] == 0

    plan = post(client, data, DISPATCH).json
    assert plan["execute"] is True and plan["simulation"] is False
    assert plan["target_key"] == row["key"] and plan["target_text"] == "Hello"
    assert "TITLE_TEXT with Reply label evidence" in caplog.text
    claimed = db.reply_drafts.find_one(job_query)
    assert claimed["notification_target_mode"] == "TITLE_TEXT"
    assert claimed["lease_until"] >= claimed["reply_authorization_until"]
    assert post(client, data, DISPATCH).json["execute"] is False

    ack = dict(dispatch_id=plan["dispatch_id"], claim_id=plan["claim_id"], result="ATTEMPTED")
    for _ in range(2):
        assert post(client, ack, ACK).json == {"success": True, "delivery_status": "ATTEMPTED"}
    reported = db.reply_drafts.find_one(job_query)
    assert reported["record_kind"] == "device_reported_attempt" and reported["attempts"] == 1


@pytest.mark.parametrize("actions", [
    ["reply"], ["Reply later"], ["Reply", "Reply"], ["Reply", {}], [{"title": "Reply"}],
])
def test_title_text_reply_label_accepts_only_the_observed_label_format(actions):
    row = dict(title="Synthetic", text="Hello", actions=actions)
    assert device.live_target_evidence(row, allow_reply_label=True) == (None, "NO_FREE_FORM_REPLY_ACTION")


def test_title_text_reply_label_cannot_bypass_native_literal_filters(monkeypatch, client):
    monkeypatch.setenv("ENABLE_MACRODROID_TITLE_TEXT_REPLY_LABEL", "true")
    data = queue(client, text="Hello?")
    data["active_notifications"][0]["actions"] = ["Reply"]
    assert post(client, data, DISPATCH).json == stopped("NO_SAFE_TARGET", simulation=False)


@pytest.mark.parametrize("text", ["Which day?", "What does * [item] \\ mean?",
                                  "What is this emoji 🌻?\nCould you explain?"])
def test_ingest_generate_approve_and_ack_simulation_with_literal_text(client, monkeypatch, text):
    from intelligence import reply_generation
    from repositories.batch_repository import create_batch
    from services.message_analysis_service import process_batch

    auto.configure({"simulation": True})
    monkeypatch.setenv("ENABLE_WHATSAPP_DISPATCH", "false")
    monkeypatch.setenv("ENABLE_WHATSAPP_AUTO_DISPATCH", "false")
    monkeypatch.setattr(reply_generation, "reason_batch", lambda *_: reply_generation.ConversationPlan(
        intent="QUESTION", category="Casual", formality="INFORMAL", priority="LOW", requires_reply=True,
        needs_history=False, context_kind="PUBLIC_OR_SELF_CONTAINED", reply="Sunday works as a suggestion."))
    incoming = sample(text)
    row = incoming["active_notifications"][0]
    del row["actions"]
    capture = post(client, incoming)
    assert capture.status_code == 200
    mid, cid = map(ObjectId, (capture.json["message_id"], capture.json["conversation_id"]))
    assert client.patch(f"/api/conversations/{cid}/profile", headers=USER,
                        json={"user_verified": True, "reply_allowed": True}).status_code == 200
    batch = create_batch({"conversation_id": cid, "message_ids": [mid]})
    db.analysis_batches.update_one({"_id": batch["_id"]}, {"$set": {"status": "PROCESSING", "attempts": 1}})
    process_batch(dict(batch, status="PROCESSING", attempts=1))
    draft = db.reply_drafts.find_one({"batch_id": batch["batch_id"]})
    assert draft["approval_status"] == "PENDING_APPROVAL"
    approved = client.patch(f"/api/reply-drafts/{draft['_id']}", headers=USER, json={
        "approval_status": "APPROVED", "approved_reply": draft["generated_reply"], "version": draft["version"]})
    assert approved.status_code == 200, approved.json
    data = dict(active_notifications=[row], live=False, snapshot_at_ms=time.time_ns() // 1_000_000)

    changed = dict(row, text=text.replace("?", "") if "?" in text else text + " changed")
    assert post(client, dict(data, active_notifications=[changed]), DISPATCH).json == stopped("NO_SAFE_TARGET")
    assert post(client, dict(data, active_notifications=[row, row]), DISPATCH).json == stopped("NO_SAFE_TARGET")
    plan = post(client, data, DISPATCH).json
    assert plan["claim_id"] and plan["dispatch_id"] == approved.json["dispatch_id"]
    assert plan == stopped("SIMULATED", dispatch_id=plan["dispatch_id"], claim_id=plan["claim_id"])
    assert post(client, data, DISPATCH).json == stopped("NO_PENDING_DISPATCH")
    ack = dict(dispatch_id=plan["dispatch_id"], claim_id=plan["claim_id"], result="SIMULATED")
    assert post(client, dict(ack, result="ATTEMPTED"), ACK).status_code == 400
    for _ in range(2):
        assert post(client, ack, ACK).json == {"success": True, "delivery_status": "SIMULATED"}
    saved = db.reply_drafts.find_one({"_id": draft["_id"]})
    assert saved["attempts"] == 1 and "reply_authorized_at" not in saved
    assert "notification_target_mode" not in saved


def test_claim_and_authorization_rejections_are_logged(client, caplog, monkeypatch):
    data = queue(client, live=False)
    job_query = {"device_notification.notification_tag": data["active_notifications"][0]["tag"]}
    transition = auto.transition

    def change_version_before_claim(*args, **kwargs):
        db.reply_drafts.update_one(job_query, {"$inc": {"version": 1}})
        return transition(*args, **kwargs)

    monkeypatch.setattr(auto, "transition", change_version_before_claim)
    assert post(client, data, DISPATCH).json == stopped("BLOCKED")
    assert "stage=claim simulation=True reason=APPROVED_REPLY_CHANGED" in caplog.text

    data = queue(client)

    def pause_after_claim(*args, **kwargs):
        job = transition(*args, **kwargs)
        if "claim_id" not in args[1]:
            auto.configure({"kill_switch": True})
        return job

    monkeypatch.setattr(auto, "transition", pause_after_claim)
    response = post(client, data, DISPATCH)
    assert response.status_code == 409 and "reply" not in response.json
    assert "stage=authorization simulation=False reason=DELIVERY_POLICY_BLOCKED" in caplog.text
    assert data["active_notifications"][0]["key"] not in caplog.text


@pytest.mark.parametrize("outcome", ["SIMULATED", "ATTEMPTED", "FAILED", "UNKNOWN_DELIVERY",
                                     "NOTIFICATION_UNAVAILABLE"])
def test_plan(client, outcome):
    live = outcome != "SIMULATED"
    data = queue(client, live)
    plan = post(client, data, DISPATCH).json
    assert plan["execute"] == live, plan
    assert ("reply" in plan) == live
    assert not post(client, data, DISPATCH).json["execute"]
    ack = dict(dispatch_id=plan["dispatch_id"], claim_id=plan["claim_id"], result=outcome)
    assert post(client, dict(ack, claim_id="wrong"), ACK).status_code == 409
    for _ in range(2):
        assert post(client, ack, ACK).json["delivery_status"] == outcome


def test_fail_closed(client):
    data = queue(client)
    row = data["active_notifications"][0]
    for rows in ([], [row, dict(row, isGroupSummary=True)], [dict(row, actions=[])],
                 [dict(row, tag="other")], [dict(row, text="changed")], [dict(row, isGroupSummary=True)]):
        assert not post(client, dict(data, active_notifications=rows), DISPATCH).json["execute"]
    assert not post(client, dict(data, snapshot_at_ms=0), DISPATCH).json["execute"]
    with ThreadPoolExecutor(3) as pool:
        responses = list(pool.map(lambda _: post(app.app.test_client(), data, DISPATCH), range(3)))
    assert sum(r.json.get("execute", False) for r in responses) == 1


def test_source_events(client):
    data = sample()
    ids = []
    for _ in range(2):
        data["trigger"]["event_id"] = uuid4().hex
        result = post(client, data).json
        ids.append(result["message_id"])
        assert post(client, data).json["message_id"] == ids[-1]
    assert ids[0] != ids[1]


@pytest.mark.parametrize("changes", [dict(isGroupSummary=True), dict(key=None),
                                     dict(title="WhatsApp", text="Connecting")])
def test_ignore(client, changes):
    data = sample()
    row = data["active_notifications"][0]
    row.update(changes)
    data["trigger"].update(title=row["title"], text=row["text"])
    assert post(client, data).json["ignored"]


def test_lost_ack(client):
    from datetime import timedelta
    data = queue(client)
    plan = post(client, data, DISPATCH).json
    ack = dict(dispatch_id=plan["dispatch_id"], claim_id=plan["claim_id"], result="ATTEMPTED")
    assert client.post(ACK, json=ack).status_code == 401
    db.reply_drafts.update_one({"dispatch_id": plan["dispatch_id"]},
                               {"$set": {"lease_until": auto.now()-timedelta(seconds=1)}})
    assert post(app.app.test_client(), ack, ACK).status_code == 409
    assert db.reply_drafts.find_one({"dispatch_id": plan["dispatch_id"]})["delivery_status"] == "UNKNOWN_DELIVERY"
    assert not post(client, data, DISPATCH).json["execute"]


def test_group_capture(client):
    data = sample()
    data["trigger"]["title"] = data["active_notifications"][0]["title"] = "Team: Sam"
    result = post(client, data).json
    message = db.messages.find_one({"_id": ObjectId(result["message_id"])})
    assert message["conversation_type"] == "GROUP"
    assert message["sender_name"] == "Sam"


@pytest.mark.parametrize("block", ["revoked", "paused", "expired", "superseded"])
def test_policy(client, block):
    from datetime import timedelta
    data = queue(client)
    row = data["active_notifications"][0]
    job = db.reply_drafts.find_one({"device_notification.notification_tag": row["tag"]})
    if block == "revoked":
        db.contact_profiles.update_one({"conversation_id": job["conversation_id"]},
                                       {"$set": {"reply_allowed": False}})
    elif block == "paused":
        auto.configure({"kill_switch": True})
    elif block == "expired":
        auto.drafts.update_one({"_id": job["_id"]}, {"$set": {"expires_at": auto.now()-timedelta(seconds=1)}})
    else:
        newer = sample("New question")
        newer["active_notifications"][0].update(tag=row["tag"], key=row["key"])
        assert post(client, newer).status_code == 200
    assert not post(client, data, DISPATCH).json["execute"]


def test_expired_response(client, monkeypatch):
    from datetime import timedelta
    data = queue(client)
    transition = auto.transition

    def delayed(*args, **kwargs):
        job = transition(*args, **kwargs)
        if job.get("reply_authorized_at"):
            stamp = auto.now() + timedelta(seconds=6)
            monkeypatch.setattr(auto, "now", lambda: stamp)
        return job

    monkeypatch.setattr(auto, "transition", delayed)
    plan = post(client, data, DISPATCH).json
    assert plan == stopped("RECHECK_FAILED", simulation=False)
    assert not post(client, data, DISPATCH).json["execute"]


def test_dashboard_device_failures(client, caplog):
    data = sample("Synthetic private content")
    data["active_notifications"] = []
    data["snapshot_at_ms"] = int(time.time()*1000) - 80
    assert post(client, data).json["ignored"]
    poll = queue(client, live=False)
    poll["snapshot_at_ms"] -= 4000
    assert post(client, poll, DISPATCH).json["reason"] == "STALE_SNAPSHOT"
    diagnostics = client.get("/api/dashboard", headers=USER).json["device_diagnostics"]
    assert diagnostics["capture"]["reason"] == "unresolved_snapshot"
    assert diagnostics["capture"]["age_ms"] >= 80
    assert diagnostics["dispatch"]["reason"] == "STALE_SNAPSHOT"
    assert diagnostics["dispatch"]["age_ms"] >= 4000
    assert "Synthetic private content" not in caplog.text + str(diagnostics)
    assert "unresolved_snapshot" in caplog.text
    assert post(client, poll | {"snapshot_at_ms": int(time.time()*1000)}, DISPATCH).json["reason"] == "SIMULATED"
