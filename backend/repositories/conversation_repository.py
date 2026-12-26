from datetime import datetime, timezone

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from config.database import conversations_collection


def resolve_notification_conversation(conversation_type, display, message_time, reference=None, event_id=None):
    """Prefer device identity, otherwise reuse an unambiguous named conversation."""
    if reference:
        return get_or_create_conversation(conversation_type, "ref:" + reference, message_time)
    name = display.strip()
    if name.casefold() not in {"whatsapp", "whatsapp business", "unknown", ""}:
        matches = list(conversations_collection.find({
            "conversation_type": conversation_type,
            "$or": [{"display_name": name}, {"conversation_name": name},
                    {"conversation_name": "name:" + name}],
        }).limit(2))
        if len(matches) == 1:
            conversations_collection.update_one({"_id": matches[0]["_id"]},
                                               {"$max": {"last_message_at": message_time}})
            return matches[0]["_id"]
        if not matches:
            return get_or_create_conversation(conversation_type, "name:" + name, message_time)
        # Multiple historical records can exist from the old per-event mapping.
        from config.database import contact_profiles_collection
        candidates = list(conversations_collection.find({
            "conversation_type": conversation_type, "display_name": name}, {"_id": 1}))
        verified = list(contact_profiles_collection.find({
            "conversation_id": {"$in": [row["_id"] for row in candidates]},
            "user_verified": True,
        }).limit(2))
        if len(verified) == 1:
            cid = verified[0]["conversation_id"]
            conversations_collection.update_one({"_id": cid}, {"$max": {"last_message_at": message_time}})
            return cid
    from uuid import uuid4
    return get_or_create_conversation(conversation_type, "unbound:" + (event_id or uuid4().hex), message_time)


def list_conversations(limit=100):
    return list(conversations_collection.find({}).sort("last_message_at", -1)
                .limit(max(1, min(int(limit), 100))))


def get_or_create_conversation(conversation_type, conversation_name, message_time):
    """Return one conversation ObjectId, creating it atomically when needed."""
    try:
        conversation = conversations_collection.find_one_and_update(
            {
                "conversation_type": conversation_type,
                "conversation_name": conversation_name,
            },
            {
                "$setOnInsert": {
                    "created_at": datetime.now(timezone.utc),
                },
                "$max": {
                    "last_message_at": message_time,
                },
            },
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError:
        # Another request created it between our lookup and upsert.
        conversation = conversations_collection.find_one(
            {
                "conversation_type": conversation_type,
                "conversation_name": conversation_name,
            }
        )
    return conversation["_id"]
