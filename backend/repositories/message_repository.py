import re

from config.database import messages_collection


def insert_message(conversation_id, parsed_notification, event_id=None, *, message_id=None):
    """Insert one parsed notification and return its MongoDB ObjectId."""
    message_document = {
        "conversation_id": conversation_id,
        "sender_name": parsed_notification.get("sender_name"),
        "message_type": parsed_notification.get("message_type"),
        "content": parsed_notification.get("content"),
        "notification_title": parsed_notification.get("notification_title"),
        "notification_text": parsed_notification.get("notification_text"),
        "notification_metadata": parsed_notification.get("notification_metadata", {}),
        "device_notification": parsed_notification.get("device_notification", {}),
        "device_direction": parsed_notification.get("device_direction"),
        "device_is_group_summary": parsed_notification.get("device_is_group_summary"),
        "notification_slot": parsed_notification.get("notification_slot"),
        "capture_id": parsed_notification.get("capture_id"),
        "auto_capture_eligible": parsed_notification.get("auto_capture_eligible", False),
        "unresolved_identity": bool(parsed_notification.get("unresolved_identity")),
        # Outgoing device echoes are history only and must never enter the
        # incoming analysis buffer.
        "pending_buffer": parsed_notification.get("direction") != "outgoing",
        "direction": parsed_notification.get("direction", "incoming"),
        "recipient_reference": parsed_notification.get("recipient_reference"),
        "notification_id": parsed_notification.get("notification_id"),
        "conversation_type": parsed_notification.get("sender_type"),
        "record_kind": "notification_message",
        "outgoing_verified": False,
        "notification_count": parsed_notification.get("notification_count"),
        "capture_provenance": parsed_notification.get("capture_provenance", {
            "source": "unclassified_local_insert", "completeness": "UNKNOWN",
            "reason": "Capture completeness has not been established."}),
        "received_at": parsed_notification["received_at"],
    }
    if "notification_at" in parsed_notification:
        message_document["notification_at"] = parsed_notification["notification_at"]
    if message_id is not None:
        message_document["_id"] = message_id
    if parsed_notification.get("notification_snapshot"):
        message_document["notification_snapshot"] = parsed_notification["notification_snapshot"]
    for field in ("sender_reference", "participant_contact_id"):
        if parsed_notification.get(field):
            message_document[field] = parsed_notification[field]
    staged = parsed_notification.get("message_object_id")
    if staged:
        message_document.update(_id=staged, pending_buffer=False, snapshot_staged=True)
    identity_fields = ("conversation_id", "content",
                       "direction", "recipient_reference")
    if not staged:
        identity_fields = (*identity_fields, "notification_title", "notification_text", "sender_reference")
    if event_id:
        existing = messages_collection.find_one({"event_id": event_id})
        if existing:
            if any(existing.get(key) != message_document.get(key) for key in identity_fields):
                raise ValueError("Event conversation mismatch")
            return existing["_id"]
        message_document["event_id"] = event_id
    from pymongo.errors import DuplicateKeyError
    try:
        return messages_collection.insert_one(message_document).inserted_id
    except DuplicateKeyError:
        if message_id is not None and messages_collection.find_one(
                {"_id": message_id, "capture_id": message_document["capture_id"]}, {"_id": 1}):
            return message_id
        for field in ("event_id", "notification_snapshot"):
            if field in message_document:
                existing = messages_collection.find_one({field: message_document[field]})
                if existing:
                    if all(existing.get(k) == message_document.get(k) for k in identity_fields):
                        return existing["_id"]
                    raise ValueError("Notification identity collision") from None
        if staged and messages_collection.find_one({"_id": staged, "capture_id": message_document["capture_id"]}):
            return staged
        raise


def get_latest_messages(conversation_id, limit=20):
    """Return the newest messages for a conversation, newest first."""
    safe_limit = max(1, min(int(limit), 100))
    return list(
        messages_collection.find({"conversation_id": conversation_id})
        .sort("received_at", -1)
        .limit(safe_limit)
    )


def get_message(message_id):
    return messages_collection.find_one({"_id": message_id})


def get_history_before(conversation_id, received_at, message_id, limit=12):
    """Get only older messages from this conversation, oldest first."""
    documents = list(messages_collection.find({
        "conversation_id": conversation_id,
        "$or": [{"received_at": {"$lt": received_at}},
                {"received_at": received_at, "_id": {"$lt": message_id}}],
    }).sort([("received_at", -1), ("_id", -1)]).limit(max(1, min(int(limit), 15))))
    return list(reversed(documents))


def search_keyword_messages(conversation_id, query, before, excluded_ids=None, limit=10):
    words = [word for word in re.findall(r"[^\s.,?!:;]+", str(query or "")) if len(word) > 2][:6]
    if not words:
        return []
    pattern = "|".join(re.escape(word) for word in words)
    query_filter = {"conversation_id": conversation_id,
                    "content": {"$regex": pattern, "$options": "i"},
                    "received_at": {"$lte": before}}
    if excluded_ids:
        query_filter["_id"] = {"$nin": list(excluded_ids)}
    return list(messages_collection.find(query_filter).sort("received_at", -1).limit(limit))
