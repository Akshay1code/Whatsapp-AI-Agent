"""Atomic fallback deduplication for notification retries."""
import hashlib
import os
import re
from datetime import datetime, timedelta, timezone
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from config.database import notification_dedup_collection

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
