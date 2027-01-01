"""Single-process approval and device delivery service."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from threading import RLock
from uuid import uuid4
import os
import logging

from pymongo import ReturnDocument
from werkzeug.exceptions import Conflict, NotFound, BadRequest

from config.database import database as db
from intelligence.decision_engine import risky, is_sensitive
from intelligence.retrieval.context_builder import redact
from repositories.notification_identity_repository import LEGACY_REFERENCE

IST = ZoneInfo("Asia/Kolkata")
lock = RLock()
drafts = db.reply_drafts
logger = logging.getLogger(__name__)
CANCELLABLE = {"$or": [{"delivery_status": "QUEUED"},
                       {"delivery_status": "CLAIMED", "simulation": {"$ne": False}}]}
DEFAULTS = dict(mode="HUMAN_APPROVAL", kill_switch=False, allow_groups=False,
                quiet_start=0, quiet_end=0, hourly_limit=10, simulation=True,
                fallback="Message received.", blocked_categories=["Finance", "Health", "Legal"])


class DeviceTransitionConflict(Conflict):
    def __init__(self, diagnostic_code, description=None):
        super().__init__(description=description)
        self.diagnostic_code = diagnostic_code


def now():
    return datetime.now(timezone.utc)


def live_delivery_enabled(cfg):
    return (os.getenv("ENABLE_WHATSAPP_DISPATCH") == "true" and cfg["simulation"] is False
            and cfg["kill_switch"] is False and cfg["mode"] != "ANALYSIS_ONLY")


def dispatch_mode(cfg):
    if cfg["kill_switch"] or cfg["mode"] == "ANALYSIS_ONLY":
        return "PAUSED"
    if cfg["simulation"]:
        return "SIMULATION"
    return "WHATSAPP" if live_delivery_enabled(cfg) else "DISABLED"


def missing_dispatch_binding(draft, source):
    if LEGACY_REFERENCE.fullmatch(draft.get("recipient_reference") or ""):
        return "This draft has a legacy recipient reference. A verified WhatsApp notification is required."
    if (not draft.get("recipient_reference") or not draft.get("notification_id")
            or not source.get("capture_id") or source.get("recipient_reference") != draft["recipient_reference"]):
        return ("This draft has no bound WhatsApp recipient or notification target. "
                "The four-field capture can be used for drafting only.")


def live_source_block_reason(message, reference):
    if (message.get("direction") != "incoming" or message.get("device_direction") not in (None, "incoming")
            or (message.get("sender_name") or "").strip().casefold() == "you"
            or (message.get("capture_provenance") or {}).get("source") == "android_notification_outgoing_echo"):
        return "The original capture is not an incoming WhatsApp message."
    if message.get("conversation_type") != "PERSONAL" or message.get("unresolved_identity"):
        return "Live dispatch requires an identified personal conversation."
    if message.get("recipient_reference") != reference:
        return "The original capture has a different recipient reference."
    if (message.get("device_notification") or {}).get("package_name") != "com.whatsapp":
        return "The original capture must identify its WhatsApp package as com.whatsapp."
    if message.get("device_is_group_summary") is None:
        return "The original capture is missing is_group_summary. A fresh notification must include the observed Boolean."
    if message.get("device_is_group_summary") is not False or message.get("notification_count") is not None:
        return "The original capture is a summary or represents multiple notifications."
    if not (message.get("capture_id") and message.get("notification_title") and message.get("notification_text")):
        return "The original capture is missing its capture ID, notification title or notification text."
    return None


def owner_confirmed_source(draft, source, cfg):
    confirmation = draft.get("owner_confirmation") or {}
    return (cfg["mode"] == "HUMAN_APPROVAL" and draft.get("approval_source") == "HUMAN"
            and draft.get("incoming_ids") == [source["_id"]] and draft["message_id"] == source["_id"]
            and confirmation.get("incoming") is True and confirmation.get("confirmed_at") is not None
            and confirmation.get("version") == draft.get("version")
            and confirmation.get("capture_id") == draft.get("capture_id") == source.get("capture_id")
            and confirmation.get("recipient_reference") == draft.get("recipient_reference")
            == source.get("recipient_reference"))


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
            drafts.update_many({**CANCELLABLE, "conversation_id": {"$nin": ids or []}},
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
            drafts.update_many(CANCELLABLE,
                               {"$set": {"delivery_status": "CANCELLED"}})
        else:
            if data.get("simulation") is True:
                drafts.update_many({"delivery_status": "QUEUED", "simulation": False},
                    {"$set": {"delivery_status": "CANCELLED", "failure_reason": "Simulation enabled"}})
            if data.get("mode") == "HUMAN_APPROVAL":
                drafts.update_many({"delivery_status": "QUEUED", "approval_source": "AUTOMATIC"},
                    {"$set": {"delivery_status": "CANCELLED", "failure_reason": "Automatic replies disabled globally"}})
        return settings()


SUPERSEDED_DRAFT_REASON = "A newer message superseded this draft. Review the latest draft."


def latest_incoming(conversation_id):
    return db.messages.find_one({"conversation_id": conversation_id, "direction": {"$ne": "outgoing"}},
                                {"received_at": 1}, sort=[("received_at", -1), ("_id", -1)])


def delivery_block_reason(draft, *, review=False):
    cfg = settings()
    live = not draft.get("simulation", True)
    if cfg["kill_switch"] or cfg["mode"] == "ANALYSIS_ONLY":
        return "Reply delivery is paused in Automation settings."
    if live and not live_delivery_enabled(cfg):
        return "Live dispatch is disabled by the backend configuration."
    cid = draft["conversation_id"]
    rule = cfg.get("instruction", {})
    if rule.get("status") == "ACTIVE" and cid not in rule["selected"]:
        return "An active owner instruction blocks replies to this conversation."
    profile = db.contact_profiles.find_one({"conversation_id": cid}) or {}
    conversation = db.conversations.find_one({"_id": cid}) or {}
    if profile.get("user_verified") is not True or profile.get("reply_allowed") is not True:
        return "Verify this conversation and enable replies in Contact Settings before approving."
    fact_id = (draft.get("personalization") or {}).get("fact_id")
    if fact_id:
        from intelligence.personalization import facts
        if fact_id not in profile.get("shared_fact_ids", []) or not any(
                fact["id"] == fact_id and fact["value"].casefold() in draft["generated_reply"].casefold()
                for fact in facts()):
            return "The shared fact changed, expired or was revoked. Review a fresh draft."
    kind = conversation.get("conversation_type")
    if kind == "GROUP":
        if live:
            return "Group drafts can be queued in simulation only. Select Simulation in Automation settings."
        if not cfg["allow_groups"] and not profile.get("group_allowed"):
            return "Enable Allow permitted groups in Automation settings and Allow group replies in this group's Contact Settings."
        if not cfg["allow_groups"]:
            return "Enable Allow permitted groups in Automation settings to simulate a group reply."
        if not profile.get("group_allowed"):
            return "Enable Allow group replies in this group's Contact Settings."
    elif kind != "PERSONAL":
        return "The conversation identity must be resolved before approving delivery."
    reference = draft.get("recipient_reference")
    if live and (not reference or conversation.get("conversation_name") != "ref:" + reference
                 or draft.get("manual_notification_match")):
        return "Live dispatch requires a verified, reference-bound personal conversation."
    start, end = cfg["quiet_start"], cfg["quiet_end"]
    if (now().astimezone(IST).hour - start) % 24 < (end - start) % 24:
        return "Reply delivery is paused during the configured quiet hours."
    category = draft.get("category", "").casefold()
    if category in [c.casefold() for c in cfg["blocked_categories"]]:
        return "This draft's category is blocked by Automation settings."
    text = draft["generated_reply"]
    if not text.strip() or risky(text) or redact(text) != text or "[REDACTED]" in text:
        return "The reply did not pass the delivery safety checks."
    sources = draft.get("incoming_ids", [])
    if not sources or draft["message_id"] not in sources:
        return "The draft is missing its original notification sources."
    messages = list(db.messages.find({"_id": {"$in": sources}, "conversation_id": cid}))
    if len(messages) != len(sources):
        return "The draft sources do not all belong to this conversation."
    if kind == "GROUP":
        contacts = {item.get("participant_contact_id") for item in messages}
        if not conversation.get("conversation_name", "").startswith("ref:"):
            return "This group has no stable device recipient reference. Receive a new identified group notification."
        if None in contacts:
            return "A sender in this draft still needs identity resolution in Group participants."
        if db.contact_profiles.count_documents(
                {"conversation_id": {"$in": list(contacts)}, "user_verified": True}) != len(contacts):
            return "Verify each sender in this draft under Group participants before approving."
    for item in messages:
        if live:
            reason = live_source_block_reason(item, reference)
            if reason:
                return reason
            if item.get("device_direction") is None and not owner_confirmed_source(draft, item, cfg):
                if cfg["mode"] != "HUMAN_APPROVAL" or draft.get("approval_source") != "HUMAN":
                    return "Unverified direction requires a manual approval in Human Approval mode."
                if sources != [item["_id"]]:
                    return "A batch with unverified direction requires simulation or manual sending outside the agent."
                if not review:
                    return "Confirm the incoming message and intended recipient in Reply approvals before live dispatch."
        if (item.get("recipient_reference") != reference
                or is_sensitive(item.get("content")) or risky(item.get("content"))):
            return "The original messages did not pass recipient or safety checks."
        if item["_id"] == draft["message_id"] and item.get("notification_id") != draft.get("notification_id"):
            return "The draft no longer matches its original notification."
    last = latest_incoming(cid)
    if not last or last["_id"] != draft["message_id"]:
        return SUPERSEDED_DRAFT_REASON
    if last["received_at"].replace(tzinfo=timezone.utc) <= now() - timedelta(hours=24):
        return "The original notification is older than the 24-hour approval window."
    return None


def permitted(draft):
    return delivery_block_reason(draft) is None


def cancel_unverified_contact(contact_id):
    """Cancel pending dispatches tied to the contact, including group sources."""
    active = CANCELLABLE
    changes = {"$set": {"delivery_status": "CANCELLED", "failure_reason": "Contact verification revoked"}}
    drafts.update_many({**active, "conversation_id": contact_id}, changes)
    group_ids = db.group_memberships.distinct("group_id", {"contact_id": contact_id})
    for job in drafts.find({**active, "conversation_id": {"$in": group_ids}}, {"incoming_ids": 1}):
        if db.messages.find_one({"_id": {"$in": job.get("incoming_ids", [])},
                                 "participant_contact_id": contact_id}, {"_id": 1}):
            drafts.update_one({**active, "_id": job["_id"]}, changes)
def automatic_profile(draft, source):
    cfg = settings()
    if cfg["mode"] != "SELECTIVE_AUTO_REPLY" or cfg["kill_switch"]:
        return None
    if not draft["simulation"] and (cfg["simulation"] or
            os.getenv("ENABLE_WHATSAPP_AUTO_DISPATCH") != "true"):
        return None
    reference = source.get("recipient_reference")
    ids = draft.get("incoming_ids") or []
    if not (reference and reference == draft.get("recipient_reference") and ids
            and source.get("capture_id") and source.get("capture_id") == draft.get("capture_id")
            and ids[-1] == source["_id"] and draft.get("automatic_candidate") is True):
        return None
    if not db.conversations.find_one({"_id": draft["conversation_id"],
            "conversation_type": "PERSONAL", "conversation_name": "ref:" + reference}):
        return None
    profile = db.contact_profiles.find_one({"conversation_id": draft["conversation_id"],
        "auto_reply_allowed": True, "user_verified": True, "reply_allowed": True})
    enabled_at = (profile or {}).get("auto_reply_enabled_at")
    if not enabled_at or profile.get("relationship_type") in {"ACADEMIC", "PROFESSIONAL"}:
        return None
    items = list(db.messages.find({"_id": {"$in": ids}, "conversation_id": draft["conversation_id"]}))
    deadline = (now() - timedelta(minutes=5)).replace(tzinfo=None)
    if len(items) != len(ids) or any(
        item.get("auto_capture_eligible") is not True or not item.get("event_id")
        or not item.get("capture_id") or item.get("direction") != "incoming"
        or item.get("device_direction") != "incoming" or item.get("device_is_group_summary") is not False
        or item.get("conversation_type") != "PERSONAL" or item.get("message_type") != "TEXT"
        or item.get("recipient_reference") != reference
        or item.get("device_notification", {}).get("package_name") != "com.whatsapp"
        or item["received_at"] <= max(enabled_at, deadline)
        for item in items
    ):
        return None
    return profile


def device_offer_rejection(job):
    if LEGACY_REFERENCE.fullmatch(job.get("recipient_reference") or ""):
        return "LEGACY_RECIPIENT_REFERENCE"
    if job.get("conversation_id") and job.get("message_id"):
        latest = latest_incoming(job["conversation_id"])
        if latest and latest["_id"] != job["message_id"]:
            return "DRAFT_SUPERSEDED"
    if job.get("simulation", True):
        return None
    if not permitted(job):
        return "DELIVERY_POLICY_BLOCKED"
    if job.get("approval_source") != "AUTOMATIC":
        return None
    source = db.messages.find_one({"_id": job["message_id"], "conversation_id": job["conversation_id"]})
    return None if source and automatic_profile(job, source) else "AUTOMATIC_ELIGIBILITY_REVOKED"


def offer_to_device(job):
    return device_offer_rejection(job) is None


def cancel_queued_device_draft(job, reason, *, fields=()):
    details = {"code": reason}
    if fields:
        details["fields"] = fields
    drafts.update_one(
        {"_id": job["_id"], "dispatch_id": job["dispatch_id"], "delivery_status": "QUEUED",
         "attempts": 0, "expires_at": {"$gt": now()}},
        {"$set": {"delivery_status": "CANCELLED", "updated_at": now(),
                  "failure_reason": reason, "failure_details": [details]}},
    )


def reserve_contact_slot(profile, field):
    """Atomically reserve a slot across workers. Failed transitions consume the slot."""
    stamp = now().replace(tzinfo=None)
    previous = profile.get(field, [])
    recent = [at for at in previous if at > stamp - timedelta(hours=1)]
    if len(recent) >= profile.get("auto_reply_hourly_limit", 3):
        return False
    if recent and recent[-1] > stamp - timedelta(seconds=profile.get("auto_reply_cooldown_seconds", 60)):
        return False
    return bool(db.contact_profiles.update_one({
        "_id": profile["_id"], "updated_at": profile["updated_at"], "auto_reply_allowed": True,
        field: previous if field in profile else {"$exists": False},
    }, {"$set": {field: [*recent, stamp]}}).matched_count)


def queue_automatic(draft):
    if not draft or draft.get("dispatch_id"):
        return None
    try:
        return approve(draft["_id"], {"version": draft["version"],
            "approved_reply": draft["generated_reply"], "approval_status": "APPROVED"}, automatic=True)
    except Conflict:
        return None


def notification_match_reasons(job, data, expected_package):
    """Describe exact-match failures without exposing notification content."""
    reasons = []
    if data["match"] != "EXACT":
        reasons.append({"code": "NOTIFICATION_NOT_EXACT", "match": data["match"]})
    for field in ("capture_id", "recipient_reference"):
        if data.get(field) != job.get(field):
            reasons.append({"code": "IDENTITY_MISMATCH", "field": field})
    for field in ("notification_title", "notification_text"):
        if data.get(field) != job.get(field):
            reasons.append({"code": "CAPTURE_MISMATCH", "field": field})
    if data.get("package_name") != expected_package:
        reasons.append({"code": "PACKAGE_MISMATCH"})
    if type(data.get("match_count")) is not int or data["match_count"] != 1:
        reasons.append({"code": "MATCH_COUNT_NOT_ONE"})
    if data.get("is_group_summary", False) is not False:
        reasons.append({"code": "GROUP_SUMMARY"})
    return reasons


def title_text_target_reasons(job, data, *, server_exact_regex=False):
    reasons = []
    if job.get("simulation", True) or job.get("approval_source") != "HUMAN" or settings()["mode"] != "HUMAN_APPROVAL":
        reasons.append({"code": "TITLE_TEXT_REQUIRES_HUMAN_APPROVAL"})
    binding = data.get("notification_target_bound")
    filters = [(job.get(field) or "").strip() for field in ("notification_title", "notification_text")]
    invalid_filters = {""} if server_exact_regex else {"", "*", "?"}
    if (data.get("notification_filters_literal") is not True
            or (binding is not False and binding is not None)
            or any(value in invalid_filters for value in filters)):
        reasons.append({"code": "TITLE_TEXT_FILTERS_NOT_LITERAL"})
    count = data.get("notification_filter_match_count")
    if type(count) is not int or count != 1:
        reasons.append({"code": "TITLE_TEXT_FILTER_MATCH_COUNT_NOT_ONE"})
    return reasons


def approved_capture_reasons(job, expected_package):
    reasons = []
    source = db.messages.find_one({"_id": job["message_id"], "conversation_id": job["conversation_id"]})
    if not source:
        reasons.append({"code": "SOURCE_CAPTURE_MISSING"})
    elif (not job.get("capture_id")
          or any(source.get(k) != job.get(k) for k in ("capture_id", "notification_title", "notification_text"))
          or (source.get("device_notification") or {}).get("package_name", "com.whatsapp") != expected_package):
        reasons.append({"code": "SOURCE_CAPTURE_MISMATCH"})
    if (job.get("approval_status") != "APPROVED" or job.get("approved_version") != job.get("version")
            or not job.get("approved_reply") or job["approved_reply"] != job.get("generated_reply")):
        reasons.append({"code": "APPROVED_REPLY_CHANGED"})
    return source, reasons


def authorize_title_text_reply(job, data, *, server_exact_regex=False):
    if (job.get("notification_target_mode") != "TITLE_TEXT" or job["delivery_status"] != "CLAIMED"
            or not data.get("claim_id") or data["claim_id"] != job.get("claim_id")
            or job.get("reply_authorized_at")):
        raise DeviceTransitionConflict("AUTHORIZATION_CLAIM_UNAVAILABLE",
                                       "Title/text claim is unavailable or already authorized.")
    package = (job.get("device_notification") or {}).get("package_name", "com.whatsapp")
    reasons = notification_match_reasons(job, data, package) + title_text_target_reasons(
        job, data, server_exact_regex=server_exact_regex)
    _, capture_reasons = approved_capture_reasons(job, package)
    reasons.extend(capture_reasons)
    if (data.get("notification_target_mode") != "TITLE_TEXT" or data.get("is_group_summary") is not False
            or not data.get("observed_recipient_reference")
            or data["observed_recipient_reference"] != job.get("recipient_reference")):
        reasons.append({"code": "TITLE_TEXT_TARGET_RECHECK_FAILED"})
    if reasons:
        raise DeviceTransitionConflict(reasons[0]["code"], reasons[0]["code"])
    reason = delivery_block_reason(job)
    if reason:
        code = "DRAFT_SUPERSEDED" if reason == SUPERSEDED_DRAFT_REASON else "DELIVERY_POLICY_BLOCKED"
        raise DeviceTransitionConflict(code, reason)
    stamp = now()
    deadline = min(stamp + timedelta(seconds=5), job["lease_until"].replace(tzinfo=timezone.utc),
                   job["expires_at"].replace(tzinfo=timezone.utc))
    result = drafts.find_one_and_update(
        {"_id": job["_id"], "delivery_status": "CLAIMED", "claim_id": data["claim_id"],
         "reply_authorized_at": {"$exists": False}, "lease_until": {"$gt": stamp}, "expires_at": {"$gt": stamp}},
        {"$set": {"reply_authorized_at": stamp, "reply_authorization_until": deadline},
         "$push": {"provenance_history": {"kind": "title_text_reply_authorized", "at": stamp}}},
        return_document=ReturnDocument.AFTER,
    )
    if not result:
        raise DeviceTransitionConflict("AUTHORIZATION_RESERVATION_LOST",
                                       "Title/text claim expired or was already authorized.")
    return result


def sweep():
    stamp = now()
    expired = drafts.update_many({"delivery_status": "QUEUED", "expires_at": {"$lte": stamp}},
                       {"$set": {"delivery_status": "EXPIRED","updated_at":stamp,"failure_reason":"Queue deadline elapsed"}})
    timed_out = drafts.update_many({"delivery_status": "CLAIMED", "$or": [
        {"lease_until": {"$lte": stamp}}, {"expires_at": {"$lte": stamp}}]},
        {"$set": {"delivery_status": "UNKNOWN_DELIVERY","updated_at":stamp,"failure_reason":"Claim timed out"}})
    if expired.modified_count or timed_out.modified_count:
        logger.warning("Device dispatch sweep expired_queue=%d timed_out_claims=%d",
                       expired.modified_count, timed_out.modified_count)


def approve(key, payload, *, automatic=False):
    with lock:
        draft = drafts.find_one({"_id": key})
        if not draft:
            raise NotFound()
        if automatic and draft.get("personalization"):
            raise Conflict(description="Personalized drafts require human approval.")
        if payload.keys() - {"version", "approved_reply", "approval_status", "delivery_mode", "owner_confirmation"} or not {"version", "approved_reply", "approval_status"} <= payload.keys():
            raise BadRequest()
        if "delivery_mode" in payload and payload["delivery_mode"] not in ("WHATSAPP", "SIMULATION"):
            raise BadRequest()
        confirmation = payload.get("owner_confirmation")
        if "owner_confirmation" in payload and (automatic or not isinstance(confirmation, dict)
                or confirmation.keys() != {"incoming", "capture_id", "recipient_reference"}
                or confirmation["incoming"] is not True
                or not all(isinstance(confirmation[k], str) and confirmation[k]
                           for k in ("capture_id", "recipient_reference"))):
            raise BadRequest()
        if (type(payload.get("version")) is not int or payload["version"] != draft.get("version")
                or payload.get("approved_reply") != draft["generated_reply"]):
            raise Conflict()
        if draft.get("dispatch_id"):
            sweep()
            return drafts.find_one({"_id": key})
        simulation = payload.get("delivery_mode", "SIMULATION" if settings()["simulation"] else "WHATSAPP") == "SIMULATION"
        source = db.messages.find_one({"_id": draft["message_id"], "conversation_id": draft["conversation_id"]}) or {}
        approval_source = "AUTOMATIC" if automatic else "HUMAN"
        draft["approval_source"] = approval_source
        draft.pop("owner_confirmation", None)
        matching = {k: source.get(k) for k in ("notification_title", "notification_text",
                                               "capture_id", "notification_slot", "device_notification")}
        reason = missing_dispatch_binding(draft, source)
        if reason:
            raise Conflict(description=reason)
        if automatic:
            if draft.get("automatic_candidate") is not True:
                raise Conflict()
            draft.update(matching, simulation=simulation)
            profile = automatic_profile(draft, source)
            if not profile:
                raise Conflict()
        if not simulation:
            draft.update(matching, simulation=False)
            if source.get("conversation_type") == "GROUP":
                raise Conflict(description="Group drafts can be queued in simulation only. Select Simulation in Automation settings.")
            if not live_delivery_enabled(settings()):
                raise Conflict(description="Live dispatch is disabled by the backend configuration.")
        if confirmation:
            if (simulation or source.get("device_direction") is not None
                    or confirmation["capture_id"] != source.get("capture_id")
                    or confirmation["recipient_reference"] != source.get("recipient_reference")
                    or confirmation["recipient_reference"] != draft.get("recipient_reference")):
                raise Conflict(description="The owner confirmation does not match this live capture and recipient. Review the draft again.")
            draft["owner_confirmation"] = {**confirmation, "version": payload["version"], "confirmed_at": now()}
        profile = db.contact_profiles.find_one({"conversation_id": draft["conversation_id"]}) or {}
        if profile.get("user_verified") is not True or profile.get("reply_allowed") is not True:
            raise Conflict(description="Verify this contact and enable replies in its contact settings before approving.")
        reason = delivery_block_reason(draft)
        if reason:
            raise Conflict(description=reason)
        if drafts.count_documents({"delivery_status": {"$in": ["QUEUED", "CLAIMED"]}}, limit=500) >= 500:
            raise Conflict()
        if automatic and not reserve_contact_slot(profile, "auto_queued_at"):
            raise Conflict()
        stamp = now()
        kind = "automatically_queued_draft" if automatic else "approved_draft"
        changes = dict(approval_status="APPROVED", approved_reply=payload["approved_reply"],
                       approved_version=payload["version"], dispatch_id=uuid4().hex, draft_id=key,
                       delivery_status="QUEUED", attempts=0,
                       simulation=simulation, updated_at=stamp,
                       queued_at=stamp, expires_at=stamp + timedelta(minutes=5),
                       approval_source=approval_source,
                       record_kind=kind)
        changes.update(matching)
        provenance = [{"kind": kind, "at": stamp}]
        if confirmation:
            changes["owner_confirmation"] = draft["owner_confirmation"]
            provenance.append({"kind": "owner_confirmed_incoming_and_recipient",
                               "at": draft["owner_confirmation"]["confirmed_at"]})
        result = drafts.find_one_and_update(
            {"_id": key, "approval_status": "PENDING_APPROVAL", "version": payload["version"],
             "generated_reply": payload["approved_reply"], "created_at": {"$gt": stamp - timedelta(hours=24)}},
            {"$set": changes, "$push": {"provenance_history": {"$each": provenance}}},
            return_document=ReturnDocument.AFTER)
        if not result:
            raise Conflict()
        return result


def transition(dispatch_id, data, claim=False, *, server_exact_regex=False):
    with lock:
        sweep()
        job = drafts.find_one({"dispatch_id": dispatch_id})
        if not job:
            raise NotFound()
        match = data.get("match")
        if match not in ("EXACT", "MISSING", "EXPIRED", "AMBIGUOUS"):
            raise BadRequest()
        if claim and "claim_id" in data and (
                job.get("notification_target_mode") == "TITLE_TEXT"
                or data.get("notification_target_mode") == "TITLE_TEXT"):
            return authorize_title_text_reply(job, data, server_exact_regex=server_exact_regex)
        expected = "QUEUED" if claim else "CLAIMED"
        query = {"_id": job["_id"], "delivery_status": expected}
        if not claim:
            if not data.get("claim_id") or data["claim_id"] != job.get("claim_id"):
                raise Conflict()
            query["claim_id"] = data["claim_id"]
        # Notification metadata identifies a slot. The device independently
        # confirms the live recipient and exact text within that slot.
        expected_package = (job.get("device_notification") or {}).get("package_name", "com.whatsapp")
        cancellation_reasons = notification_match_reasons(job, data, expected_package)
        if claim:
            if LEGACY_REFERENCE.fullmatch(job.get("recipient_reference") or ""):
                raise DeviceTransitionConflict("LEGACY_RECIPIENT_REFERENCE",
                                               "Legacy recipient reference cannot be claimed.")
            if job["delivery_status"] != expected:
                raise DeviceTransitionConflict("CLAIM_NO_LONGER_QUEUED")
            observed = data.get("observed_recipient_reference")
            live = not job.get("simulation", True)
            target_mode = data.get("notification_target_mode", "EXACT_KEY")
            if target_mode not in ("EXACT_KEY", "TITLE_TEXT"):
                raise BadRequest()
            if (live and not observed) or (observed is not None and observed != job.get("recipient_reference")):
                cancellation_reasons.append({"code": "OBSERVED_RECIPIENT_MISMATCH"})
            if target_mode == "TITLE_TEXT":
                cancellation_reasons.extend(title_text_target_reasons(job, data, server_exact_regex=server_exact_regex))
            if live and (data.get("is_group_summary") is not False
                         or (target_mode == "EXACT_KEY" and data.get("notification_target_bound") is not True)):
                cancellation_reasons.append({"code": "LIVE_TARGET_NOT_BOUND"})
            source, capture_reasons = approved_capture_reasons(job, expected_package)
            cancellation_reasons.extend(capture_reasons)
            if not cancellation_reasons:
                policy_reason = delivery_block_reason(job)
                if policy_reason:
                    code = "DRAFT_SUPERSEDED" if policy_reason == SUPERSEDED_DRAFT_REASON else "DELIVERY_POLICY_BLOCKED"
                    cancellation_reasons.append({"code": code, "reason": policy_reason})
        exact = not cancellation_reasons
        changes = {"delivery_status": "CANCELLED"}
        if not claim and job["delivery_status"] == data.get("result") and data.get("result") in (
                "SIMULATED", "ATTEMPTED", "FAILED", "UNKNOWN_DELIVERY", "NOTIFICATION_UNAVAILABLE") and exact:
            return job
        if not claim and not exact:
            raise Conflict()
        if (not claim and data.get("result") == "ATTEMPTED"
                and job.get("notification_target_mode") == "TITLE_TEXT" and not job.get("reply_authorized_at")):
            raise Conflict(description="Title/text reply was never authorized.")
        if not claim and exact and data.get("result") in ("UNKNOWN_DELIVERY", "NOTIFICATION_UNAVAILABLE"):
            changes["delivery_status"] = data["result"]
        elif exact:
            if claim:
                recent = drafts.count_documents({"claimed_at": {"$gt": now() - timedelta(hours=1)}})
                if recent >= settings()["hourly_limit"]:
                    raise DeviceTransitionConflict("CLAIM_HOURLY_LIMIT")
                profile = automatic_profile(job, source) if job.get("approval_source") == "AUTOMATIC" else None
                if job.get("approval_source") != "AUTOMATIC" or (
                        profile and reserve_contact_slot(profile, "auto_claimed_at")):
                    changes.update(delivery_status="CLAIMED", claim_id=uuid4().hex,
                                   claimed_at=now(), lease_until=now() + timedelta(seconds=60), attempts=1)
                    if not job.get("simulation", True):
                        changes["notification_target_mode"] = target_mode
                else:
                    cancellation_reasons = [{"code": "AUTOMATIC_AUTHORIZATION_OR_RATE_LIMIT"}]
            else:
                if data.get("result") not in (("SIMULATED" if job.get("simulation", True) else "ATTEMPTED"), "FAILED"):
                    raise BadRequest()
                changes["delivery_status"] = data["result"]
        query["expires_at"] = {"$gt": now()}
        if not claim:
            query["lease_until"] = {"$gt": now()}
        changes["updated_at"] = now()
        if changes["delivery_status"] in ("FAILED","UNKNOWN_DELIVERY","CANCELLED"):
            if changes["delivery_status"] == "CANCELLED":
                changes["failure_reason"] = cancellation_reasons[0]["code"]
                changes["failure_details"] = cancellation_reasons
            else:
                changes["failure_reason"] = "Device reported " + changes["delivery_status"]
        update = {"$set": changes}
        if changes["delivery_status"] == "CLAIMED":
            entry = {"kind": "device_claim", "at": now()}
            if not job.get("simulation", True):
                entry["notification_target_mode"] = target_mode
                entry["notification_target_bound"] = target_mode == "EXACT_KEY"
            update["$push"] = {"provenance_history": entry}
        if changes["delivery_status"] == "ATTEMPTED":
            changes["record_kind"] = "device_reported_attempt"
            update["$push"] = {"provenance_history": {"kind": "device_reported_attempt", "at": now()}}
        if changes["delivery_status"] == "SIMULATED":
            changes["record_kind"] = "simulated_dispatch"
            update["$set"]["record_kind"] = "simulated_dispatch"
            update["$push"] = {"provenance_history": {"kind": "simulated_dispatch", "at": now()}}
        result = drafts.find_one_and_update(query, update, return_document=ReturnDocument.AFTER)
        if not result:
            if not claim:
                completed = drafts.find_one({"_id": job["_id"], "claim_id": data["claim_id"],
                    "delivery_status": data.get("result")})
                if completed:
                    return completed
            raise DeviceTransitionConflict("CLAIM_RESERVATION_LOST" if claim else "ACK_RESERVATION_LOST")
        if changes["delivery_status"] in ("FAILED","UNKNOWN_DELIVERY"):
            from services.reminders import alert
            alert("dispatch:"+dispatch_id, changes["failure_reason"], job["conversation_id"], [job["message_id"]])
        return result
