from datetime import datetime, timezone

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from config.database import conversations_collection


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
