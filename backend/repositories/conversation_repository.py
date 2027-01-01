from datetime import datetime, timezone
import json

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from config.database import conversations_collection


def resolve_notification_conversation(conversation_type, display, message_time, reference=None, event_id=None,
                                      android_slot=None):
    """Keep legacy name-only observations separate from reference-bound identities."""
    if reference:
        return get_or_create_conversation(conversation_type, "ref:" + reference, message_time)
    name = display.strip()
    if android_slot is not None:
        # This is an observation stream, isolated from legacy name buckets
        # and verified identities. A slot can be reused across distinct titles.
        return get_or_create_conversation(
            conversation_type, "android:" + json.dumps([name, str(android_slot)]), message_time)
    if name.casefold() not in {"whatsapp", "whatsapp business", "unknown", ""}:
        return get_or_create_conversation(conversation_type, "name:" + name, message_time)
    from uuid import uuid4
    return get_or_create_conversation(conversation_type, "unbound:" + (event_id or uuid4().hex), message_time)


def list_conversations(limit=100):
    return list(conversations_collection.find({"identity_only": {"$ne": True}}).sort("last_message_at", -1)
                .limit(max(1, min(int(limit), 100))))


def get_or_create_conversation(conversation_type, conversation_name, message_time, *, identity_only=False):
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
                    **({"identity_only": True} if identity_only else {}),
                },
                **({} if identity_only else {"$max": {"last_message_at": message_time},
                                             "$unset": {"identity_only": ""}}),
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
        if not identity_only:
            conversations_collection.update_one({"_id": conversation["_id"]},
                {"$max": {"last_message_at": message_time}, "$unset": {"identity_only": ""}})
    return conversation["_id"]
