from pymongo import ReturnDocument
from datetime import datetime, timedelta, timezone

from config.database import memory_jobs_collection


def enqueue_memory_job(message_id, conversation_id, message_ids=None):
    memory_jobs_collection.update_one(
        {"message_id": message_id},
        {"$setOnInsert": {"message_id": message_id, "conversation_id": conversation_id,
                           "message_ids": message_ids or [message_id],
                           "status": "pending", "created_at": datetime.now(timezone.utc)}},
        upsert=True,
    )


def claim_memory_job():
    return memory_jobs_collection.find_one_and_update(
        {"$or": [{"status": "pending"}, {"status": "processing",
          "started_at": {"$lt": datetime.now(timezone.utc) - timedelta(minutes=5)}}]},
        {"$set": {"status": "processing", "started_at": datetime.now(timezone.utc)}},
        sort=[("created_at", 1)], return_document=ReturnDocument.AFTER
    )


def finish_memory_job(job_id, status, error=None):
    owner = {"_id": job_id}
    if isinstance(job_id, dict):
        owner = {"_id": job_id["_id"], "started_at": job_id["started_at"], "status": "processing"}
    update = {"status": status, "updated_at": datetime.now(timezone.utc)}
    if error:
        update["error"] = type(error).__name__
    memory_jobs_collection.update_one(owner, {"$set": update})
