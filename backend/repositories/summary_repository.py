from datetime import datetime, timezone

from config.database import conversation_summaries_collection


def get_summary(conversation_id):
    return conversation_summaries_collection.find_one({"conversation_id": conversation_id})


def save_summary(conversation_id, covered_message_ids, summary, last_processed_message_id, previous=None):
    now = datetime.now(timezone.utc)
    conversation_summaries_collection.update_one(
        {"conversation_id": conversation_id, "updated_at": previous},
        {"$set": {"covered_message_ids": covered_message_ids, "summary": summary,
                   "last_processed_message_id": last_processed_message_id,
                   "updated_at": now}, "$setOnInsert": {"created_at": now}},
        upsert=previous is None,
    )
