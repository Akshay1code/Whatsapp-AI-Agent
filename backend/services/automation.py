"""Single-process approval and device delivery service."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from threading import RLock
from uuid import uuid4
import os

from pymongo import ReturnDocument
from werkzeug.exceptions import Conflict, NotFound, BadRequest

from config.database import database as db
from intelligence.decision_engine import risky, is_sensitive
from intelligence.retrieval.context_builder import redact

IST = ZoneInfo("Asia/Kolkata")
lock = RLock()
drafts = db.reply_drafts
DEFAULTS = dict(mode="HUMAN_APPROVAL", kill_switch=False, allow_groups=False,
                quiet_start=0, quiet_end=0, hourly_limit=10, simulation=True,
                fallback="Message received.", blocked_categories=["Finance", "Health", "Legal"])


def now():
    return datetime.now(timezone.utc)


def real_dispatch_allowed(draft):
    title = os.getenv("WHATSAPP_TEST_CONTACT_TITLE", "")
    return (os.getenv("ENABLE_WHATSAPP_TEST_DISPATCH") == "true"
            and bool(title) and draft.get("notification_title") == title
            and bool(draft.get("notification_text"))
            and settings()["mode"] == "HUMAN_APPROVAL")


def settings():
    values = db.settings.find_one({"_id": "global"}, {"_id": 0}) or {}
    instruction = values.get("instruction")
    if instruction and instruction["status"] == "ACTIVE" and instruction.get("expires_at") and instruction["expires_at"].replace(tzinfo=timezone.utc) <= now():
        instruction["status"] = "EXPIRED"
        changes = {"instruction":instruction}
        if instruction.get("prior_rule"):
            changes = {"instruction":instruction["prior_rule"],"last_instruction":instruction}
        db.settings.update_one({"_id":"global","instruction.id":instruction["id"],"instruction.status":"ACTIVE"},{"$set":changes})
        values.update(changes)
    return {**DEFAULTS, **values}


def restrict(ids=None, clear=False):
    # Overlay restrictions so expiry never overwrites a later owner change.
    with lock:
        previous = settings()
        stamp = now()
        expiry = (stamp.astimezone(IST) + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        item = dict(id=uuid4().hex, type="SELECTED" if ids else "PAUSE_TODAY",
                    scope="CONTACTS" if ids else "ALL", selected=ids or [],
                    started_at=stamp, expires_at=None if ids else expiry,
                    previous={k: previous[k] for k in DEFAULTS}, status="ACTIVE")
        active = previous.get("instruction",{})
        if active.get("status")=="ACTIVE":
            if ids and active["type"]=="PAUSE_TODAY":
                raise Conflict()
            if not ids and not clear:
                item["prior_rule"] = active if active["type"]=="SELECTED" else active.get("prior_rule")
        if clear and active.get("prior_rule") and active.get("status")=="ACTIVE":
            changes = {"instruction":active["prior_rule"],"last_instruction":{**active,"status":"CANCELLED"}}
        else:
            changes = {"instruction.status":"CANCELLED"} if clear else {"instruction":item}
        db.settings.update_one({"_id":"global"},{"$set":changes},upsert=True)
        if not clear:
            drafts.update_many({"delivery_status": {"$in": ["QUEUED","CLAIMED"]}, "conversation_id": {"$nin": ids or []}},
                               {"$set": {"delivery_status":"CANCELLED"}})
        return settings()


def configure(data):
    if not data or data.keys() - DEFAULTS.keys():
        raise BadRequest()
    for key, value in data.items():
        if type(value) is not type(DEFAULTS[key]):
            raise BadRequest()
        if key == "mode" and value not in ("ANALYSIS_ONLY", "HUMAN_APPROVAL", "SELECTIVE_AUTO_REPLY"):
            raise BadRequest()
        if key.startswith("quiet") and not 0 <= value <= 23:
            raise BadRequest()
        if key == "hourly_limit" and not 1 <= value <= 100:
            raise BadRequest()
        if key == "fallback" and value not in ("Message received.", "Thanks for the message.", "Message mil gaya."):
            raise BadRequest()
        if key == "blocked_categories" and (len(value) > 50 or any(
                not isinstance(v, str) or not 0 < len(v) <= 60 for v in value)):
            raise BadRequest()
    with lock:
        db.settings.update_one({"_id": "global"}, {"$set": data}, upsert=True)
        if data.get("kill_switch") or data.get("mode") == "ANALYSIS_ONLY":
            drafts.update_many({"delivery_status": {"$in": ["QUEUED", "CLAIMED"]}},
                               {"$set": {"delivery_status": "CANCELLED"}})
        return settings()


def permitted(draft):
    if not draft.get("simulation", True) and not real_dispatch_allowed(draft):
        return False
    cfg = settings()
    cid = draft["conversation_id"]
    rule = cfg.get("instruction", {})
    if rule.get("status") == "ACTIVE" and cid not in rule["selected"]:
        return False
    profile = db.contact_profiles.find_one({"conversation_id": cid}) or {}
    conversation = db.conversations.find_one({"_id": cid}) or {}
    if cfg["kill_switch"] or cfg["mode"] == "ANALYSIS_ONLY":
        return False
    if profile.get("user_verified") is not True or profile.get("reply_allowed") is not True:
        return False
    if conversation.get("conversation_type") != "PERSONAL" and not (
            conversation.get("conversation_type") == "GROUP" and cfg["allow_groups"] and profile.get("group_allowed")):
        return False
    start, end = cfg["quiet_start"], cfg["quiet_end"]
    if (now().astimezone(IST).hour - start) % 24 < (end - start) % 24:
        return False
    category = draft.get("category", "").casefold()
    if category in [c.casefold() for c in cfg["blocked_categories"]]:
        return False
    text = draft["generated_reply"]
    if not text.strip() or risky(text) or redact(text) != text or "[REDACTED]" in text:
        return False
    sources = draft.get("incoming_ids", [])
    if not sources or draft["message_id"] not in sources:
        return False
    messages = list(db.messages.find({"_id": {"$in": sources}, "conversation_id": cid}))
    if len(messages) != len(sources):
        return False
    for item in messages:
        if draft.get("manual_notification_match") and item.get("notification_title") != draft.get("notification_title"):
            return False
        if (item.get("recipient_reference") != draft["recipient_reference"] and not draft.get("manual_notification_match") or
                is_sensitive(item.get("content")) or risky(item.get("content"))):
            return False
        if item["_id"] == draft["message_id"] and item.get("notification_id") != draft["notification_id"] and not draft.get("manual_notification_match"):
            return False
    last = db.messages.find_one({"conversation_id": cid, "direction": {"$ne": "outgoing"}},
                                sort=[("received_at", -1), ("_id", -1)])
    return bool(last and last["_id"] == draft["message_id"] and
                last["received_at"].replace(tzinfo=timezone.utc) > now() - timedelta(hours=24))


def dispatch_validation_reasons(job, data, *, exact=None):
    """Return safe, structured reasons why a device transition is rejected."""
    reasons = []
    for field in ("notification_id", "recipient_reference"):
        if data.get(field) != job.get(field):
            reasons.append({"code": "IDENTITY_MISMATCH", "field": field})
    if not job.get("simulation", True):
        for field in ("notification_title", "notification_text"):
            if data.get(field) != job.get(field):
                reasons.append({"code": "CAPTURE_MISMATCH", "field": field})
    profile = db.contact_profiles.find_one({"conversation_id": job["conversation_id"]}) or {}
    conversation = db.conversations.find_one({"_id": job["conversation_id"]}) or {}
    cfg = settings()
    if profile.get("user_verified") is not True:
        reasons.append({"code": "CONTACT_NOT_VERIFIED"})
    if profile.get("reply_allowed") is not True:
        reasons.append({"code": "REPLIES_NOT_ALLOWED"})
    if conversation.get("conversation_type") != "PERSONAL":
        reasons.append({"code": "NON_PERSONAL_CONVERSATION"})
    if cfg.get("kill_switch"):
        reasons.append({"code": "KILL_SWITCH_ACTIVE"})
    if cfg.get("mode") == "ANALYSIS_ONLY":
        reasons.append({"code": "ANALYSIS_ONLY_MODE"})
    if exact is False and not reasons:
        reasons.append({"code": "NOTIFICATION_NOT_EXACT"})
    return reasons


def sweep():
    stamp = now()
    drafts.update_many({"delivery_status": "QUEUED", "expires_at": {"$lte": stamp}},
                       {"$set": {"delivery_status": "EXPIRED","updated_at":stamp,"failure_reason":"Queue deadline elapsed"}})
    drafts.update_many({"delivery_status": "CLAIMED", "$or": [
        {"lease_until": {"$lte": stamp}}, {"expires_at": {"$lte": stamp}}]},
        {"$set": {"delivery_status": "UNKNOWN_DELIVERY","updated_at":stamp,"failure_reason":"Claim timed out"}})


def approve(key, payload):
    with lock:
        draft = drafts.find_one({"_id": key})
        if not draft:
            raise NotFound()
        if payload.keys() - {"version", "approved_reply", "approval_status", "delivery_mode"} or not {"version", "approved_reply", "approval_status"} <= payload.keys():
            raise BadRequest()
        if "delivery_mode" in payload and payload["delivery_mode"] not in ("WHATSAPP", "SIMULATION"):
            raise BadRequest()
        if (type(payload.get("version")) is not int or payload["version"] != draft.get("version")
                or payload.get("approved_reply") != draft["generated_reply"]):
            raise Conflict()
        if draft.get("dispatch_id"):
            sweep()
            return drafts.find_one({"_id": key})
        simulation = payload.get("delivery_mode", "SIMULATION" if settings()["simulation"] else "WHATSAPP") == "SIMULATION"
        source = db.messages.find_one({"_id": draft["message_id"], "conversation_id": draft["conversation_id"]}) or {}
        matching = {k: source.get(k) for k in ("notification_title", "notification_text",
                                               "capture_id", "notification_slot", "device_notification")}
        if not simulation:
            draft.update(matching, simulation=False)
            if not real_dispatch_allowed(draft):
                raise Conflict(description="Real dispatch is disabled or this notification is outside the single allowlisted test contact. Draft retained for manual sending.")
            if source.get("conversation_type") != "PERSONAL":
                raise Conflict(description="Only a personal test-contact notification can be dispatched.")
            if not draft.get("recipient_reference") or not draft.get("notification_id"):
                matching.update(manual_notification_match=True,
                                recipient_reference="test:" + str(draft["conversation_id"]),
                                notification_id="capture:" + str(draft["message_id"]))
                draft.update(matching)
        if not draft.get("notification_id") or not draft.get("recipient_reference"):
            raise Conflict(description="Cannot send this draft: the incoming MacroDroid notification has no recipient_reference or notification_id. Configure both identifiers on the phone and receive a new message.")
        profile = db.contact_profiles.find_one({"conversation_id": draft["conversation_id"]}) or {}
        if profile.get("user_verified") is not True or profile.get("reply_allowed") is not True:
            raise Conflict(description="Verify this contact and enable replies in its contact settings before approving.")
        if not permitted(draft):
            raise Conflict()
        if drafts.count_documents({"delivery_status": {"$in": ["QUEUED", "CLAIMED"]}}, limit=500) >= 500:
            raise Conflict()
        stamp = now()
        changes = dict(approval_status="APPROVED", approved_reply=payload["approved_reply"],
                       approved_version=payload["version"], dispatch_id=uuid4().hex, draft_id=key,
                       delivery_status="QUEUED", attempts=0,
                       simulation=(payload["delivery_mode"] == "SIMULATION" if "delivery_mode" in payload else settings()["simulation"]), updated_at=stamp,
                       queued_at=stamp, expires_at=stamp + timedelta(minutes=5),
                       record_kind="approved_draft")
        changes.update(matching)
        result = drafts.find_one_and_update(
            {"_id": key, "approval_status": "PENDING_APPROVAL", "version": payload["version"],
             "generated_reply": payload["approved_reply"], "created_at": {"$gt": stamp - timedelta(hours=24)}},
            {"$set": changes, "$push": {"provenance_history": {"kind": "approved_draft", "at": stamp}}},
            return_document=ReturnDocument.AFTER)
        if not result:
            raise Conflict()
        return result


def transition(dispatch_id, data, claim=False):
    with lock:
        sweep()
        job = drafts.find_one({"dispatch_id": dispatch_id})
        if not job:
            raise NotFound()
        match = data.get("match")
        if match not in ("EXACT", "MISSING", "EXPIRED", "AMBIGUOUS"):
            raise BadRequest()
        expected = "QUEUED" if claim else "CLAIMED"
        query = {"_id": job["_id"], "delivery_status": expected}
        if not claim:
            if not data.get("claim_id") or data["claim_id"] != job.get("claim_id"):
                raise Conflict()
            query["claim_id"] = data["claim_id"]
        exact = match == "EXACT" and all(data.get(k) == job[k] for k in ("notification_id", "recipient_reference"))
        if not job.get("simulation", True):
            exact = exact and all(data.get(k) == job.get(k) for k in ("notification_title", "notification_text"))
        for field in ("package_name", "notification_tag", "notification_key", "android_notification_id"):
            if field in job.get("device_notification", {}):
                exact = exact and data.get(field) == job["device_notification"].get(field)
        changes = {"delivery_status": "CANCELLED"}
        cancellation_reasons = []
        if not claim and job["delivery_status"] == data.get("result") and data.get("result") in (
                "SIMULATED", "ATTEMPTED", "FAILED", "UNKNOWN_DELIVERY", "NOTIFICATION_UNAVAILABLE") and exact:
            return job
        if not claim and exact and data.get("result") in ("UNKNOWN_DELIVERY", "NOTIFICATION_UNAVAILABLE"):
            changes["delivery_status"] = data["result"]
        elif not claim and data.get("result") == "UNKNOWN_DELIVERY":
            changes["delivery_status"] = "UNKNOWN_DELIVERY"
        elif exact and permitted(job):
            if claim:
                recent = drafts.count_documents({"claimed_at": {"$gt": now() - timedelta(hours=1)}})
                if recent >= settings()["hourly_limit"]:
                    raise Conflict()
                changes.update(delivery_status="CLAIMED", claim_id=uuid4().hex,
                               claimed_at=now(), lease_until=now() + timedelta(seconds=60), attempts=1)
            else:
                if data.get("result") not in (("SIMULATED" if job.get("simulation", True) else "ATTEMPTED"), "FAILED"):
                    raise BadRequest()
                changes["delivery_status"] = data["result"]
        elif claim:
            cancellation_reasons = dispatch_validation_reasons(job, data, exact=exact)
        query["expires_at"] = {"$gt": now()}
        if not claim:
            query["lease_until"] = {"$gt": now()}
        changes["updated_at"] = now()
        if changes["delivery_status"] in ("FAILED","UNKNOWN_DELIVERY","CANCELLED"):
            if changes["delivery_status"] == "CANCELLED":
                changes["failure_reason"] = (cancellation_reasons[0]["code"]
                                              if cancellation_reasons else "DISPATCH_VALIDATION_FAILED")
                changes["failure_details"] = cancellation_reasons or [{"code": "DISPATCH_VALIDATION_FAILED"}]
            else:
                changes["failure_reason"] = "Device reported " + changes["delivery_status"]
        update = {"$set": changes}
        if changes["delivery_status"] == "ATTEMPTED":
            changes["record_kind"] = "device_reported_attempt"
            update["$push"] = {"provenance_history": {"kind": "device_reported_attempt", "at": now()}}
        if changes["delivery_status"] == "SIMULATED":
            changes["record_kind"] = "simulated_dispatch"
            update["$set"]["record_kind"] = "simulated_dispatch"
            update["$push"] = {"provenance_history": {"kind": "simulated_dispatch", "at": now()}}
        result = drafts.find_one_and_update(query, update, return_document=ReturnDocument.AFTER)
        if not result:
            raise Conflict()
        if changes["delivery_status"] in ("FAILED","UNKNOWN_DELIVERY"):
            from services.reminders import alert
            alert("dispatch:"+dispatch_id, changes["failure_reason"], job["conversation_id"], [job["message_id"]])
        return result
