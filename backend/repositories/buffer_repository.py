from datetime import datetime, timedelta, timezone

from pymongo import ReturnDocument

from config.buffer_settings import (BUFFER_DEBOUNCE_SECONDS,
                                    BUFFER_MAX_MESSAGES,
                                    BUFFER_MAX_WAIT_SECONDS)
from config.database import conversation_buffers_collection


def append_message(conversation_id, message_id, received_at):
    now = datetime.now(timezone.utc)
    process_after = now + timedelta(seconds=BUFFER_DEBOUNCE_SECONDS)
    return conversation_buffers_collection.find_one_and_update(
        {"conversation_id": conversation_id},
        {"$setOnInsert": {"conversation_id": conversation_id,
                           "status": "ACTIVE"},
         "$addToSet": {"message_ids": message_id},
         "$min": {"first_message_at": received_at},
         "$max": {"last_message_at": received_at},
         "$set": {"process_after": process_after}},
        upsert=True, return_document=ReturnDocument.AFTER,
    )


def claim_flushable_buffer():
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=BUFFER_MAX_WAIT_SECONDS)
    return conversation_buffers_collection.find_one_and_update(
        {"status": "ACTIVE", "$and": [
            {"$or": [{"flushing_message_ids": {"$exists": True, "$ne": []}},
                     {"process_after": {"$lte": now}},
                     {"first_message_at": {"$lte": cutoff}},
                     {"$expr": {"$gte": [{"$size": "$message_ids"}, BUFFER_MAX_MESSAGES]}}]},
            {"$or": [{"message_ids": {"$ne": []}},
                     {"flushing_message_ids": {"$exists": True, "$ne": []}}]},
        ]},
        [{"$set": {"status": "FLUSHING", "flush_started_at": now,
                    "flushing_message_ids": {"$ifNull": ["$flushing_message_ids", "$message_ids"]},
                    "message_ids": {"$cond": [
                        {"$gt": [{"$size": {"$ifNull": ["$flushing_message_ids", []]}}, 0]},
                        "$message_ids", []]}}}],
        sort=[("first_message_at", 1)], return_document=ReturnDocument.AFTER,
    )


def clear_flushed_messages(conversation_id, message_ids):
    conversation_buffers_collection.update_one(
        {"conversation_id": conversation_id, "status": "FLUSHING", "flushing_message_ids": message_ids},
        {"$unset": {"flushing_message_ids": ""},
         "$set": {"status": "ACTIVE", "first_message_at": datetime.now(timezone.utc), "flush_started_at": None}},
    )


def recover_stale_buffers(lease_seconds=60):
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=lease_seconds)
    return conversation_buffers_collection.update_many(
        {"status": "FLUSHING", "flush_started_at": {"$lt": cutoff}},
        {"$set": {"status": "ACTIVE", "first_message_at": datetime.now(timezone.utc), "flush_started_at": None}},
    ).modified_count


def queue_stats():
    return {
        "active_buffers": conversation_buffers_collection.count_documents({"status": "ACTIVE", "message_ids": {"$ne": []}}),
        "flushing_buffers": conversation_buffers_collection.count_documents({"status": "FLUSHING"}),
    }
