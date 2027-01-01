import os
import json
import hashlib
import re

from flask import Flask, jsonify, request
from bson import ObjectId
from pymongo.errors import PyMongoError

from config.database import check_database_connection, create_indexes
from preprocessing.notification_parser import notification_parser
from repositories.conversation_repository import get_or_create_conversation
from repositories.message_repository import insert_message
from services.message_analysis_service import start_worker
from services.vector_index_service import start_vector_worker
from repositories.reply_draft_repository import update_draft
from repositories.contact_profile_repository import (associated_groups, ensure_contact, ensure_contact_profile,
    get_profile, record_group_membership, reply_mode, upsert_profile, verification_status)
from repositories.memory_repository import delete_memory, get_memories, update_memory
from repositories.reply_draft_repository import expire_drafts
from services.memory_service import start_memory_worker
from services.assistant_service import chat as assistant_chat
from repositories.buffer_repository import queue_stats
from repositories.batch_repository import batch_stats
from config.database import analysis_batches_collection
from datetime import datetime, timezone, timedelta
from uuid import uuid4
from repositories.assistant_repository import delete_session, list_sessions

from api import install, opaque, oid, required, string
from services import automation
from config.database import database
from werkzeug.exceptions import BadRequest, Conflict, NotFound

app = Flask(__name__)
WEBHOOK_TOKEN = os.getenv("WEBHOOK_TOKEN")


def start_background_workers():
    """Start workers explicitly from the application entry point."""
    create_indexes()
    from repositories.notification_dedup_repository import recover_pending_captures
    from repositories.notification_identity_repository import repair_legacy_notification_identities
    recover_pending_captures()
    repair_legacy_notification_identities()
    automation.sweep()
    workers = start_worker(), start_vector_worker(), start_memory_worker()
    app.extensions["agent_workers"] = workers
    return workers


install(app)


def notification_queue_available():
    return (database.messages.count_documents({"pending_buffer": True}, limit=5000) < 5000
            and database.analysis_batches.count_documents({"status": "PENDING"}, limit=5000) < 5000
            and database.memory_jobs.count_documents({"status": "pending"}, limit=5000) < 5000
            and database.vector_jobs.count_documents({"status": "pending"}, limit=10000) < 10000)


def participant_reference(value):
    # A group sender can use an explicit contact token or the exact account-
    # scoped reference already derived for the same personal notification tag.
    if isinstance(value, str) and len(value) <= 3000 and re.fullmatch(
            r"wa:[A-Za-z0-9_-]+:com\.whatsapp(?:\.w4b)?:tag:[A-Za-z0-9_-]+", value):
        return value
    return opaque(value)


def notification_provenance(conversation_id):
    from repositories.context_provenance_repository import add_capture_source
    return {"source": "android_notification", "completeness": add_capture_source(
        conversation_id, "android_notification", "INCOMPLETE",
        "Notifications can omit messages and do not observe every manually sent owner reply."),
        "reason": "Notifications can omit messages and manually sent outgoing replies."}


def notification_alerts(conversation_id, mid, text, reference):
    from services.reminders import alert
    flags = [
        (r"https?://|www\.", "Link received · verify destination"),
        (r"\b(upi|bank|pay|transfer|refund|money)\b", "Financial request or topic"),
        (r"\b(password|otp|passcode|pin|credential)\b", "Sensitive information · review privately"),
        (r"\b(urgent|immediately|verify now|claim now)\b.*https?://", "Possible phishing · urgent link"),
    ]
    for index, (pattern, reason) in enumerate(flags):
        if re.search(pattern, text or "", re.I):
            alert(f"risk:{mid}:{index}", reason, conversation_id, [mid])
    stamp = automation.now()
    if database.messages.count_documents({"conversation_id": conversation_id,
            "received_at": {"$gte": stamp - timedelta(minutes=1)},
            "notification_id": {"$type": "string"}}, limit=10) >= 10:
        alert(f"burst:{conversation_id}:{stamp:%Y%m%d%H%M}",
              "Unusual volume · ten notifications in one minute", conversation_id, [mid])
    if not reference:
        alert("identity:" + str(conversation_id), "Unverified identity · no recipient reference", conversation_id, [mid])


@app.after_request
def notification_status(response):
    path = request.path.rstrip("/")
    label = "/api/notification" if path == "/api/notification" else None
    if path == "/api/device/pending":
        label = "/api/device/pending"
    elif path.startswith("/api/device/") and path.rsplit("/", 1)[-1] in {"claim", "report"}:
        label = "/api/device/<dispatch>/" + path.rsplit("/", 1)[-1]
    if label:
        print(f"MacroDroid {request.method} {label} -> {response.status_code}", flush=True)
    return response


@app.post("/api/notification")
def notification():

    msg = request.get_json(silent=True)
    # Some MacroDroid HTTP actions label a raw JSON body as text/plain. Accept
    # only a parseable JSON object as a compatibility fallback; all field
    # validation below remains unchanged.
    if not request.is_json and request.data:
        try:
            msg = json.loads(request.data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise BadRequest() from None
    if not isinstance(msg, dict):
        raise BadRequest()
    # Establish one server-side timestamp immediately on receipt.  Never use
    # a client/device timestamp for dedupe ordering.
    received_at = datetime.now(timezone.utc)

    snapshot_at = msg.get("snapshot_at_ms")

    def ignored(reason):
        from services.device import record_failure
        age = int(received_at.timestamp() * 1000) - snapshot_at if type(snapshot_at) is int else None
        record_failure("capture", reason, age, "notification")
        return jsonify(success=True, ignored=True, reason=reason)

    raw_capture = "trigger" in msg or "active_notifications" in msg
    if raw_capture:
        from services.device import capture
        msg = capture(msg)
        if msg is None:
            return ignored("unresolved_snapshot")

    string(msg.get("sender"))
    string(msg.get("message"), 16000)
    lines = msg.get("notification_text_lines")
    if "notification_text_lines" in msg and (
            not isinstance(lines, str) or len(lines) > 64000 or "\x00" in lines):
        raise BadRequest()
    if "direction" in msg and msg["direction"] not in ("incoming", "outgoing"):
        raise BadRequest()
    if "is_group_summary" in msg and type(msg["is_group_summary"]) is not bool:
        raise BadRequest()
    if msg.get("direction") == "outgoing" or msg.get("is_group_summary") is True:
        return ignored("outgoing_or_summary")
    # Android's numeric notification id is only slot-local and is not unique.
    # Keep the raw device metadata separate from the backend capture identity.
    device_fields = ("android_notification_id", "notification_timestamp",
                     "package_name", "notification_tag", "notification_key")
    def android_metadata(value):
        # Android notification metadata is opaque platform data, not a
        # backend identifier. Preserve punctuation and line endings exactly.
        if isinstance(value, bool):
            raise BadRequest()
        if isinstance(value, int):
            if value < 0:
                raise BadRequest()
            return value
        if not isinstance(value, str) or not value or len(value) > 2048 or "\x00" in value:
            raise BadRequest()
        return value

    for field in device_fields:
        if field in msg:
            android_metadata(msg[field])
    from repositories.notification_identity_repository import PACKAGES, package_from_notification_key, tag_reference
    observed_package = package_from_notification_key(msg)
    package_name = msg.get("package_name", observed_package)
    if package_name is not None and (package_name not in PACKAGES or observed_package not in (None, package_name)):
        raise BadRequest()
    notification_tag = msg.get("notification_tag")
    notification_key = msg.get("notification_key")
    if notification_tag == "" or notification_key == "":
        raise BadRequest()
    notification_at = None
    if "notification_timestamp" in msg:
        timestamp = str(msg["notification_timestamp"])
        if not timestamp.isascii() or not timestamp.isdigit():
            raise BadRequest()
        try:
            notification_at = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=int(timestamp))
        except (ValueError, OverflowError):
            raise BadRequest() from None
    from repositories.notification_identity_repository import account_namespace
    namespace = account_namespace()
    if "recipient_reference" in msg:
        reference = opaque(msg["recipient_reference"])
    elif notification_tag and package_name:
        # Keep the raw tag in device_notification. The conversation key must
        # remain URL-safe, so encode rather than strip or normalize metadata.
        reference = tag_reference(namespace, package_name, notification_tag)
    else:
        reference = None
    notification_id = opaque(msg["notification_id"]) if "notification_id" in msg else None
    # Legacy clients may use their stable notification_id as the event key.
    # The Android numeric android_notification_id is deliberately excluded.
    event_id = opaque(msg["event_id"]) if "event_id" in msg else notification_id
    try:
        from preprocessing.notification_parser import filter_notification
        filtered = filter_notification(msg)
        if filtered["ignored"]:
            print(f"MacroDroid notification ignored reason={filtered['reason']}", flush=True)
            return ignored(filtered["reason"])
        parsed_notification = notification_parser(msg, received_at=received_at)
        if notification_at is not None:
            parsed_notification["notification_at"] = notification_at
        parsed_notification["device_direction"] = msg.get("direction")
        parsed_notification["device_is_group_summary"] = msg.get("is_group_summary")
        sender_reference = participant_reference(msg["sender_reference"]) if "sender_reference" in msg else None
        if sender_reference and parsed_notification["sender_type"] != "GROUP":
            raise BadRequest(description="sender_reference is reserved for a group participant")
        if sender_reference and sender_reference == reference:
            raise BadRequest(description="Group and participant references must be separate")
        parsed_notification["sender_reference"] = sender_reference
        parsed_notification["device_notification"] = {
            key: msg.get(key) for key in device_fields if key in msg
        }
        if package_name:
            parsed_notification["device_notification"]["package_name"] = package_name
        parsed_notification["notification_slot"] = ":".join(
            str(value) for value in (namespace, package_name or "", notification_tag or "", notification_key or ""))
        parsed_notification["auto_capture_eligible"] = bool(
            not raw_capture and reference and msg.get("event_id") and msg.get("package_name") == "com.whatsapp"
            and msg.get("direction") == "incoming" and msg.get("is_group_summary") is False
            and parsed_notification["sender_type"] == "PERSONAL"
            and parsed_notification.get("notification_count") is None)
        snapshot = None
        if reference and package_name and notification_key and msg.get("notification_timestamp") is not None:
            snapshot = hashlib.sha256(json.dumps([
                namespace, package_name, reference, notification_key, str(msg["notification_timestamp"]),
                msg["sender"], msg["message"], *([sender_reference] if sender_reference else []),
                *([{"event": event_id}] if raw_capture and event_id else [])
            ], ensure_ascii=False).encode("utf-8")).hexdigest()
            parsed_notification["notification_snapshot"] = snapshot
        parsed_notification["notification_title"] = msg["sender"]
        parsed_notification["notification_text"] = msg["message"]
        if parsed_notification.get("sender_type") == "UNRESOLVED":
            parsed_notification["unresolved_identity"] = True
            parsed_notification["sender_name"] = parsed_notification.get("sender_name") or "Unresolved WhatsApp notification"
            parsed_notification["sender_type"] = "UNRESOLVED"
        conversation_name = parsed_notification.get("group_name", parsed_notification["sender_name"])
        display = conversation_name
        probable_duplicate_check = ("android_notification_id" in msg and not event_id)
        from repositories.conversation_repository import resolve_notification_conversation
        conversation_id = resolve_notification_conversation(
            parsed_notification["sender_type"],
            display,
            parsed_notification["received_at"],
            reference=reference, event_id=event_id,
            android_slot=msg["android_notification_id"] if probable_duplicate_check else None,
        )
        if reference and parsed_notification["sender_type"] == "PERSONAL":
            ensure_contact_profile(conversation_id, received_at)
        # WhatsApp may echo a reply sent by the agent as a notification titled
        # "You". Store it as conversation history only when the device supplied
        # a stable recipient identity; never feed it back into analysis.
        if parsed_notification.get("sender_name", "").strip().casefold() == "you":
            if not reference:
                return ignored("outgoing_identity_unbound")
            parsed_notification["direction"] = "outgoing"
            parsed_notification["auto_capture_eligible"] = False
            parsed_notification["capture_id"] = str(uuid4())
            parsed_notification["capture_provenance"] = {
                "source": "android_notification_outgoing_echo",
                "completeness": "INCOMPLETE",
                "reason": "Device identified this notification as an outgoing self-message.",
            }
            parsed_notification.update(recipient_reference=reference, notification_id=notification_id)
            mid = insert_message(conversation_id, parsed_notification, event_id=event_id)
            return jsonify(success=True, message_id=str(mid), conversation_id=str(conversation_id),
                           outgoing=True)
        if lines is not None:
            if (reference and package_name and (notification_key or notification_tag)
                    and parsed_notification["sender_type"] == "PERSONAL"
                    and (get_profile(conversation_id) or {}).get("user_verified") is True):
                from repositories.notification_snapshot_repository import track_snapshot
                parsed_notification.update(recipient_reference=reference,
                                           capture_provenance=notification_provenance(conversation_id))
                # A framed entry has its own genuine ID. Legacy top-level IDs
                # alone do not establish the identity of an accumulated entry.
                parsed_notification["auto_capture_eligible"] = (
                    not raw_capture and msg.get("package_name") == "com.whatsapp" and msg.get("direction") == "incoming"
                    and msg.get("is_group_summary") is False and parsed_notification.get("notification_count") is None)
                state, captures = track_snapshot(
                    conversation_id, (namespace, package_name,
                        "key" if notification_key else "tag", notification_key or notification_tag),
                    lines, msg.get("notification_text_lines_format"), parsed_notification,
                    event_id if "event_id" in msg else None,
                    lambda text: notification_parser(dict(msg, message=text), received_at=received_at),
                    notification_queue_available)
                if state in {"QUEUE_FULL", "BUSY"}:
                    return jsonify(success=False, error=state), 429 if state == "QUEUE_FULL" else 503
                if state != "DUPLICATE":
                    for row in database.messages.find({"_id": {"$in": [item["message_id"] for item in captures]}},
                                                      {"content": 1}):
                        notification_alerts(conversation_id, row["_id"], row.get("content"), reference)
                database.conversations.update_one({"_id": conversation_id}, {"$set": {"display_name": display}})
                return jsonify(success=True, conversation_id=conversation_id, snapshot_status=state,
                               captures=captures, **(captures[-1] if captures else {}))
            parsed_notification["auto_capture_eligible"] = False
        from repositories.notification_dedup_repository import reserve, attach_message
        for field, value in (("event_id", event_id), ("notification_snapshot", snapshot)):
            if value:
                stored = database.messages.find_one({field: value})
                if not stored:
                    continue
                if (stored["conversation_id"] != conversation_id or stored.get("direction") == "outgoing"
                        or stored.get("notification_title") != msg["sender"]
                        or stored.get("notification_text") != msg["message"]
                        or stored.get("sender_reference") != sender_reference):
                    raise Conflict(description="Notification identity collision")
                return jsonify(success=True, message_id=str(stored["_id"]),
                               conversation_id=str(stored.get("conversation_id", conversation_id)),
                               capture_id=stored.get("capture_id"))
        if snapshot and not sender_reference:
            # Legacy rows predate the fingerprint index. Check their raw snapshot
            # without changing historical captures.
            timestamps = [timestamp]
            if len(timestamp) <= 18:
                timestamps.append(int(timestamp))
            stored = database.messages.find_one({
                "conversation_id": conversation_id, "recipient_reference": reference,
                "notification_snapshot": {"$exists": False}, "direction": {"$ne": "outgoing"},
                "device_notification.package_name": package_name,
                "device_notification.notification_key": notification_key,
                "device_notification.notification_timestamp": {"$in": timestamps},
                "notification_title": msg["sender"], "notification_text": msg["message"],
            })
            if stored:
                return jsonify(success=True, message_id=stored["_id"], conversation_id=conversation_id,
                               capture_id=stored.get("capture_id"))
        duplicate, prior_id, dedup_key = (False, None, None)
        # Keep the older metadata-free fallback separate from Android
        # refresh comparison and source-event/snapshot idempotency.
        if not (event_id or snapshot or probable_duplicate_check):
            duplicate, prior_id, dedup_key = reserve(
                conversation_id, sender_reference or parsed_notification["sender_name"],
                parsed_notification["message_type"], parsed_notification["content"],
                received_at=received_at)
        if duplicate:
            print(f"MacroDroid duplicate suppressed conversation={conversation_id} prior={prior_id}", flush=True)
            stored = database.messages.find_one({"_id": prior_id}, {"capture_id": 1}) if prior_id else None
            return jsonify(success=True,
                           message_id=str(prior_id) if prior_id else None,
                           conversation_id=str(conversation_id),
                           capture_id=(stored or {}).get("capture_id"))
        queue_available = notification_queue_available()
        if not queue_available and not probable_duplicate_check:
            return jsonify(success=False, error="Queue full"), 429
        parsed_notification["capture_provenance"] = notification_provenance(conversation_id)
        parsed_notification.update(recipient_reference=reference, notification_id=notification_id)
        parsed_notification["capture_id"] = str(uuid4())
        # Backend capture identity is the dispatch identity for metadata-rich
        # captures that have no legacy notification_id. Preserve a valid
        # legacy notification_id unchanged for backward compatibility; the
        # capture_id is persisted alongside it.
        if not notification_id:
            parsed_notification["notification_id"] = parsed_notification["capture_id"]
        database.conversations.update_one({"_id": conversation_id}, {"$set": {"display_name": display}})
        if sender_reference:
            contact_id = ensure_contact(sender_reference, parsed_notification["sender_name"], received_at)
            parsed_notification["participant_contact_id"] = contact_id
            record_group_membership(conversation_id, contact_id, parsed_notification["sender_name"], received_at)
        if probable_duplicate_check:
            from repositories.notification_dedup_repository import capture_recent
            result = capture_recent(conversation_id, parsed_notification, queue_available)
            if result is None:
                return jsonify(success=False, error="Queue full"), 429
            mid, capture_id, duplicate = result
            if not duplicate:
                notification_alerts(conversation_id, mid, parsed_notification.get("content"), reference)
            return jsonify(success=True, message_id=mid, conversation_id=conversation_id,
                           capture_id=capture_id)
        mid = insert_message(conversation_id, parsed_notification, event_id=event_id)
        if dedup_key:
            attach_message(dedup_key, mid)
        notification_alerts(conversation_id, mid, parsed_notification.get("content"), reference)
        stored = database.messages.find_one({"_id": mid}, {"capture_id": 1})
        return jsonify(success=True, message_id=mid, conversation_id=conversation_id,
                       capture_id=stored.get("capture_id"))
    except ValueError:
        raise Conflict() from None


@app.get("/api/reply-drafts")
def reply_drafts():
    expire_drafts(datetime.now(timezone.utc) - timedelta(hours=24))
    drafts = list(database.reply_drafts.find({"approval_status": "PENDING_APPROVAL"}).sort("_id", -1).limit(100))
    return jsonify(success=True, drafts=drafts)


@app.patch("/api/reply-drafts/<draft_id>")
def change_reply_draft(draft_id):
    key = oid(draft_id)
    data = request.json
    status = data.get("approval_status")
    if status == "APPROVED":
        job = automation.approve(key, data)
        return jsonify(success=True, dispatch_id=job["dispatch_id"], delivery_status=job["delivery_status"])
    if status not in ("REJECTED", "EXPIRED"):
        raise BadRequest()
    if not update_draft(key, status):
        raise Conflict()
    return jsonify(success=True, approval_status=status)


@app.get("/api/conversations/<conversation_id>/profile")
def get_contact_profile(conversation_id):
    from intelligence.personalization import feedback, facts
    cid = oid(conversation_id)
    conversation = required(database.conversations.find_one({"_id": cid}))
    profile = get_profile(cid) or {}
    kind = conversation["conversation_type"]
    status = (verification_status(profile) if conversation.get("conversation_name", "").startswith("ref:")
              else "NEEDS_RESOLUTION")
    return jsonify(success=True, profile=profile, identity_status=status, conversation_type=kind,
                   feedback=feedback(cid), facts=[{"id": p["id"], "value": p["value"]} for p in facts()],
                   reply_mode=reply_mode(profile),
                   contact_name=conversation.get("display_name") or conversation.get("conversation_name") or str(cid),
                   associated_groups=associated_groups(cid) if kind == "PERSONAL" else [])


@app.delete("/api/conversations/<conversation_id>/feedback/<item_id>")
def remove_correction(conversation_id, item_id):
    result = database.reply_drafts.update_one({"conversation_id": oid(conversation_id), "feedback.id": item_id},
                                               {"$pull": {"feedback": {"id": item_id}}})
    if not result.modified_count:
        raise NotFound()
    return jsonify(success=True)


def group_conversation(conversation_id):
    return required(database.conversations.find_one({"_id": oid(conversation_id), "conversation_type": "GROUP"}))


@app.get("/api/conversations/<conversation_id>/participants")
def group_participants(conversation_id):
    group_id = group_conversation(conversation_id)["_id"]
    members = list(database.group_memberships.find({"group_id": group_id}).sort("display_name", 1))
    profiles = {profile["conversation_id"]: profile for profile in database.contact_profiles.find(
        {"conversation_id": {"$in": [member["contact_id"] for member in members]}})}
    for member in members:
        member["identity_status"] = verification_status(profiles.get(member["contact_id"]))
    # Each unresolved observation is reviewable independently. A repeated
    # display label is not a participant identifier.
    query = {"conversation_id": group_id, "direction": {"$ne": "outgoing"},
             "participant_contact_id": None}
    if request.args.get("unresolved_before"):
        query["_id"] = {"$lt": oid(request.args["unresolved_before"])}
    unresolved = list(database.messages.find(query, {"sender_name": 1, "received_at": 1})
                      .sort("_id", -1).limit(31))
    return jsonify(success=True, participants=members, unresolved=unresolved[:30],
                   next_unresolved_cursor=unresolved[29]["_id"] if len(unresolved) > 30 else None)


@app.patch("/api/conversations/<conversation_id>/participants/<contact_id>")
def verify_group_participant(conversation_id, contact_id):
    group_id = group_conversation(conversation_id)["_id"]
    cid = oid(contact_id)
    required(database.group_memberships.find_one({"group_id": group_id, "contact_id": cid}))
    if request.json.keys() != {"user_verified"} or type(request.json["user_verified"]) is not bool:
        raise BadRequest()
    with automation.lock:
        verified = request.json["user_verified"]
        changes = {"user_verified": verified}
        if not verified:
            changes["auto_reply_allowed"] = False
        profile = upsert_profile(cid, changes)
        if not verified:
            automation.cancel_unverified_contact(cid)
    return jsonify(success=True, identity_status=verification_status(profile))


@app.post("/api/conversations/<conversation_id>/participants/resolve")
def resolve_group_participant(conversation_id):
    group_id = group_conversation(conversation_id)["_id"]
    data = request.json
    if data.keys() not in ({"message_id", "contact_id"}, {"message_id", "sender_reference"}):
        raise BadRequest()
    message = required(database.messages.find_one({"_id": oid(data["message_id"]),
        "conversation_id": group_id, "direction": {"$ne": "outgoing"}}))
    if "contact_id" in data:
        cid = required(database.conversations.find_one({"_id": oid(data["contact_id"]),
            "conversation_type": "PERSONAL", "conversation_name": {"$regex": "^ref:"}}))["_id"]
    else:
        reference = participant_reference(data["sender_reference"])
        if reference == message.get("recipient_reference"):
            raise BadRequest()
        cid = message.get("participant_contact_id")
        if cid and not database.conversations.find_one({"_id": cid, "conversation_name": "ref:" + reference}):
            raise Conflict(description="This message already belongs to another contact.")
        if not cid:
            cid = ensure_contact(reference, message.get("sender_name") or "Unknown participant", automation.now())
    result = database.messages.update_one({"_id": message["_id"], "conversation_id": group_id,
        "$or": [{"participant_contact_id": None}, {"participant_contact_id": cid}]},
        {"$set": {"participant_contact_id": cid, "participant_identity_source": "OWNER_RESOLVED"}})
    if not result.matched_count:
        raise Conflict(description="This message already belongs to another contact.")
    record_group_membership(group_id, cid, message.get("sender_name") or "Unknown participant",
                            message.get("received_at") or automation.now())
    return jsonify(success=True, contact_id=cid, identity_status=verification_status(get_profile(cid)))


@app.patch("/api/conversations/<conversation_id>/profile")
def change_contact_profile(conversation_id):
    from intelligence.personalization import TAGS, facts
    cid = oid(conversation_id)
    conversation = required(database.conversations.find_one({"_id": cid}))
    flags = {"reply_allowed", "user_verified", "auto_reply_allowed", "group_allowed"}
    fields = {"relationship_type", "preferred_language", "communication_style", "commonly_discussed_topics"}
    if conversation["conversation_type"] == "PERSONAL":
        fields.update({"contact_tag", "address_as", "shared_fact_ids"})
    limits = {"auto_reply_cooldown_seconds": (1, 3600), "auto_reply_hourly_limit": (1, 30)}
    changes = dict(request.json)
    if "reply_mode" in changes:
        mode = changes.pop("reply_mode")
        if (mode not in ("DISABLED", "HUMAN_APPROVAL", "AUTOMATIC_REPLY")
                or changes.keys() & {"reply_allowed", "auto_reply_allowed"}
                or conversation["conversation_type"] != "PERSONAL"):
            raise BadRequest()
        changes.update(reply_allowed=mode != "DISABLED", auto_reply_allowed=mode == "AUTOMATIC_REPLY")
    if not changes or changes.keys() - flags - fields - limits.keys():
        raise BadRequest()
    for key, value in changes.items():
        if key in flags:
            if type(value) is not bool:
                raise BadRequest()
        elif key == "shared_fact_ids":
            if not isinstance(value, list) or any(not isinstance(v, str) for v in value) or set(value) - {p["id"] for p in facts()}:
                raise BadRequest()
        elif key == "contact_tag":
            if value not in TAGS:
                raise BadRequest()
        elif key in ("address_as", "preferred_language", "communication_style"):
            if not isinstance(value, str) or len(value) > (40 if key == "address_as" else 120):
                raise BadRequest()
        elif key in limits:
            low, high = limits[key]
            if type(value) is not int or not low <= value <= high:
                raise BadRequest()
        else:
            string(value)
    with automation.lock:
        prior = get_profile(cid) or {}
        effective = {**prior, **changes}
        authorized = (effective.get("user_verified") is True and effective.get("reply_allowed") is True
                      and conversation.get("conversation_type") == "PERSONAL"
                      and conversation.get("conversation_name", "").startswith("ref:"))
        if changes.get("auto_reply_allowed") is True:
            if not authorized:
                raise Conflict(description="Automatic replies require a verified personal contact with a device recipient reference.")
            if not prior.get("auto_reply_allowed") or not prior.get("auto_reply_enabled_at"):
                changes["auto_reply_enabled_at"] = automation.now()
        elif not authorized:
            changes["auto_reply_allowed"] = False
        profile = upsert_profile(cid, changes)
        if changes.get("user_verified") is False and conversation["conversation_type"] == "PERSONAL":
            automation.cancel_unverified_contact(cid)
        if not profile.get("auto_reply_allowed"):
            database.reply_drafts.update_many({"conversation_id": cid, "delivery_status": "QUEUED",
                                               "approval_source": "AUTOMATIC"},
                                              {"$set": {"delivery_status": "CANCELLED"}})
        if profile.get("reply_allowed") is not True or profile.get("user_verified") is not True:
            database.reply_drafts.update_many({"conversation_id": cid, "delivery_status": {"$in": ["QUEUED","CLAIMED"]}},
                                             {"$set": {"delivery_status": "CANCELLED"}})
    return jsonify(success=True, profile=profile, reply_mode=reply_mode(profile))


@app.get("/api/conversations/<conversation_id>/memories")
def list_memories(conversation_id):
    required(database.conversations.find_one({"_id": oid(conversation_id)}))
    memories = get_memories(ObjectId(conversation_id))
    for memory in memories:
        memory["_id"] = str(memory["_id"])
        memory["conversation_id"] = str(memory["conversation_id"])
    return jsonify({"success": True, "memories": memories})


@app.patch("/api/memories/<memory_id>")
def correct_memory(memory_id):
    oid(memory_id)
    if not request.json or request.json.keys() - {"content", "verification_status"}:
        raise BadRequest()
    if "content" in request.json:
        string(request.json["content"])
    if request.json.get("verification_status", "INFERRED") not in ("VERIFIED", "INFERRED"):
        raise BadRequest()
    required(update_memory(oid(memory_id), request.json))
    return jsonify(success=True)


@app.delete("/api/memories/<memory_id>")
def remove_memory(memory_id):
    oid(memory_id)
    if not delete_memory(oid(memory_id)):
        from werkzeug.exceptions import NotFound
        raise NotFound()
    return jsonify(success=True)


@app.post("/api/assistant/chat")
def assistant_chat_endpoint():
    payload = request.get_json(silent=True) or {}
    if "session_id" in payload:
        opaque(payload["session_id"])
    message = payload.get("message")
    if not isinstance(message, str) or not message.strip():
        return jsonify({"success": False, "error": "message is required"}), 400
    conversation_id = payload.get("conversation_id")
    if conversation_id is not None:
        conversation_id = oid(conversation_id)
        if not database.conversations.find_one({"_id": conversation_id}):
            return jsonify({"success": False, "error": "conversation not found"}), 404
    try:
        return jsonify({"success": True, **assistant_chat(message, payload.get("session_id"), conversation_id)})
    except OverflowError:
        return jsonify({"success": False, "error": "Context too large. Narrow the request."}), 413
    except Exception:
        return jsonify({"success": False, "error": "Assistant unavailable"}), 503


@app.get("/api/assistant/sessions")
def assistant_sessions():
    sessions = list_sessions()
    for session in sessions:
        session["_id"] = str(session["_id"])
    return jsonify({"success": True, "sessions": sessions})


@app.delete("/api/assistant/sessions/<session_id>")
def delete_assistant_session(session_id):
    if not delete_session(opaque(session_id)):
        from werkzeug.exceptions import NotFound
        raise NotFound()
    return jsonify(success=True)


@app.get("/api/agent/queue-status")
def agent_queue_status():
    automation.sweep()
    stats = {**queue_stats(), **batch_stats()}
    stats["dispatch_counts"] = {row["_id"]: row["count"] for row in database.reply_drafts.aggregate([
        {"$match": {"delivery_status": {"$exists": True}}},
        {"$group": {"_id": "$delivery_status", "count": {"$sum": 1}}}
    ])}
    completed = list(analysis_batches_collection.find(
        {"status": "COMPLETED", "created_at": {"$type": "date"},
         "finished_at": {"$type": "date"}},
        {"created_at": 1, "finished_at": 1}).limit(1000))
    durations = [(item["finished_at"] - item["created_at"]).total_seconds()
                 for item in completed]
    pending = analysis_batches_collection.find_one({"status": "PENDING", "created_at": {"$type": "date"}}, sort=[("created_at", 1)])
    stats["average_processing_time_seconds"] = round(sum(durations) / len(durations), 3) if durations else 0
    stats["oldest_pending_batch_age_seconds"] = (
        max(0, (datetime.now(timezone.utc) - pending["created_at"].replace(tzinfo=timezone.utc)).total_seconds())
        if pending else 0
    )
    return jsonify({"success": True, **stats})

if __name__ == "__main__":
    try:
        check_database_connection()
        workers = start_background_workers()
    except PyMongoError:
        print("MongoDB is unavailable. Start MongoDB before sending notifications.")
        raise SystemExit(1)
    import logging
    import signal
    import sys
    import pymongo
    print(f"Backend Python environment: {sys.prefix} | PyMongo: {pymongo.__file__}", flush=True)
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        app.run(host=os.getenv("BIND_HOST", "127.0.0.1"), use_reloader=False, port=5000)
    finally:
        for worker in workers:
            worker.stop_event.set()
        for worker in workers:
            worker.join()
