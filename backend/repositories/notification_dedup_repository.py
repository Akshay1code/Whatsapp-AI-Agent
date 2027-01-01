"""Atomic deduplication for notification retries."""
import hashlib
import os
import re
from datetime import datetime, timedelta, timezone
from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from config.database import messages_collection, notification_dedup_collection
from repositories.message_repository import insert_message

def _normal(value):
    return re.sub(r"\s+", " ", str(value or "").casefold()).strip()

def _key(conversation_id, sender, message_type, content):
    raw = "|".join((str(conversation_id), _normal(sender), _normal(message_type), _normal(content)))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()

def reserve(conversation_id, sender, message_type, content, *, notification_id=None, event_id=None,
            received_at=None):
    # The webhook owns the receive timestamp.  Passing it through makes all
    # comparisons for one notification use the same backend clock value.
    now = received_at or datetime.now(timezone.utc)
    # This path is only for devices that omit stable event/notification IDs.
    # Keep the fallback short so a real repeated message later is persisted;
    # MacroDroid retries should provide an event_id for exact idempotency.
    window = max(1, int(os.getenv("NOTIFICATION_DEDUP_WINDOW_SECONDS", "5")))
    # A unique bucket document makes the first concurrent request the sole
    # owner.  Later requests in this short retry bucket are duplicates.  The
    # timestamp selects a bounded retry window; it is not treated as message
    # identity, and a later bucket permits a genuine repeated message.
    base_key = _key(conversation_id, sender, message_type, content)
    key = f"{base_key}:{int(now.timestamp()) // window}"
    update = {"$set": {"last_seen_at": now, "conversation_id": conversation_id,
                        "received_at": now},
              "$setOnInsert": {"dedup_key": key, "created_at": now, "message_id": None,
                               "notification_id": notification_id, "event_id": event_id}}
    try:
        prior = notification_dedup_collection.find_one_and_update(
            {"dedup_key": key}, update, upsert=True, return_document=ReturnDocument.BEFORE)
        if prior is None:
            return False, None, key
        return True, prior.get("message_id"), key
    except DuplicateKeyError:
        prior = notification_dedup_collection.find_one({"dedup_key": key}, {"message_id": 1})
        return True, (prior or {}).get("message_id"), key

def attach_message(key, message_id):
    notification_dedup_collection.update_one({"dedup_key": key, "message_id": None},
                                             {"$set": {"message_id": message_id}})


def _materialize_capture(state):
    insert_message(state["conversation_id"], state["pending_capture"], message_id=state["message_id"])
    update = {"$unset": {"pending_capture": ""}}
    if "duplicate_until" in state:
        update["$set"] = {"expires_at": state["duplicate_until"]}
    notification_dedup_collection.update_one(
        {"_id": state["_id"], "message_id": state["message_id"]},
        update,
    )


def recover_pending_captures():
    for state in notification_dedup_collection.find({"pending_capture": {"$exists": True}}).limit(25):
        _materialize_capture(state)


def capture_recent(conversation_id, parsed, queue_available):
    """Compare only with this conversation's last accepted Android capture."""
    metadata = parsed["device_notification"]
    identity = {
        "android_id": str(metadata["android_notification_id"]),
        "sender": parsed["sender_name"],
        "sender_reference": parsed.get("sender_reference"),
        "text": parsed["notification_text"],
    }
    key = f"android-conversation:{conversation_id}"
    if metadata.get("notification_key") is not None:
        key += ":" + str(metadata["notification_key"])
    now = parsed["received_at"]
    window = timedelta(seconds=max(1, int(os.getenv("NOTIFICATION_DEDUP_WINDOW_SECONDS", "120"))))
    state = {"_id": key, "dedup_key": key, "conversation_id": conversation_id,
             "message_id": ObjectId(), "capture_id": parsed["capture_id"],
             "accepted_at": now, "identity": identity, "pending_capture": parsed}
    while True:
        prior = notification_dedup_collection.find_one({"_id": key})
        if prior:
            if "pending_capture" in prior:
                _materialize_capture(prior)
            age = abs(now - prior["accepted_at"].replace(tzinfo=timezone.utc))
            if age < window and identity == prior["identity"]:
                messages_collection.update_one(
                    {"_id": prior["message_id"]},
                    {"$inc": {"duplicate_suppression.count": 1},
                     "$set": {"duplicate_suppression.reason": "probable_notification_refresh"},
                     "$push": {"duplicate_suppression.recent": {"$each": [{
                         "received_at": now, "title": parsed["notification_title"],
                         "notification_timestamp": metadata.get("notification_timestamp"),
                     }], "$slice": -10}}},
                )
                return prior["message_id"], prior["capture_id"], True
        if not queue_available:
            return None
        if prior:
            updated = notification_dedup_collection.replace_one(
                {"_id": key, "message_id": prior["message_id"]}, state)
            if not updated.matched_count:
                continue
        else:
            try:
                notification_dedup_collection.insert_one(state)
            except DuplicateKeyError:
                continue
        _materialize_capture(state)
        return state["message_id"], state["capture_id"], False
