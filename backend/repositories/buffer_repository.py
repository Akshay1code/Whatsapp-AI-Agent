from datetime import datetime, timedelta, timezone

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from config.buffer_settings import BUFFER_WINDOW_SECONDS
from config.database import conversation_buffers_collection


def append_message(conversation_id, message_id, received_at, notification_key=None):
    slot = {"conversation_id": conversation_id, "notification_key": notification_key}
    active = dict(slot, status="ACTIVE")
    # Older workers kept empty active documents after flushing.
    conversation_buffers_collection.update_one(
        {**active, "message_ids": [], "flushing_message_ids": {"$exists": False}},
        {"$set": {"status": "FLUSHED"}})
    while True:
        prior = conversation_buffers_collection.find_one({
            **slot, "$or": [{"message_ids": message_id}, {"flushing_message_ids": message_id}]})
        if prior:
            return prior
        # Close a window by event receipt time even when the worker is behind.
        conversation_buffers_collection.update_one(
            {**active, "process_after": {"$lte": received_at}},
            {"$set": {"status": "READY"}})
        try:
            return conversation_buffers_collection.find_one_and_update(
                {**active, "process_after": {"$gt": received_at}},
                {"$setOnInsert": {"first_message_at": received_at,
                                  "process_after": received_at + timedelta(seconds=BUFFER_WINDOW_SECONDS)},
                 "$max": {"last_message_at": received_at}, "$addToSet": {"message_ids": message_id}},
                upsert=True, return_document=ReturnDocument.AFTER)
        except DuplicateKeyError as exc:
            if "active_notification_window" not in str(exc) and "notification_key" not in str(exc):
                raise


def claim_flushable_buffer():
    now = datetime.now(timezone.utc)
    return conversation_buffers_collection.find_one_and_update(
        {"$or": [{"status": "READY"}, {"status": "ACTIVE", "process_after": {"$lte": now}}],
         "message_ids.0": {"$exists": True}},
        [{"$set": {"status": "FLUSHING", "flush_started_at": now,
                   "flushing_message_ids": "$message_ids", "message_ids": []}}],
        sort=[("first_message_at", 1)], return_document=ReturnDocument.AFTER)


def clear_flushed_messages(conversation_id, message_ids):
    conversation_buffers_collection.update_one(
        {"conversation_id": conversation_id, "status": "FLUSHING", "flushing_message_ids": message_ids},
        {"$set": {"status": "FLUSHED"}, "$unset": {"flushing_message_ids": ""}})


def recover_stale_buffers(lease_seconds=60):
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=lease_seconds)
    return conversation_buffers_collection.update_many(
        {"status": "FLUSHING", "flush_started_at": {"$lt": cutoff}},
        [{"$set": {"status": "READY", "message_ids": {"$concatArrays": [
            {"$ifNull": ["$flushing_message_ids", []]}, {"$ifNull": ["$message_ids", []]}]},
            "flushing_message_ids": "$$REMOVE"}}]).modified_count


def queue_stats():
    return {
        "active_buffers": conversation_buffers_collection.count_documents({"status": "ACTIVE", "message_ids": {"$ne": []}}),
        "flushing_buffers": conversation_buffers_collection.count_documents({"status": "FLUSHING"}),
    }
