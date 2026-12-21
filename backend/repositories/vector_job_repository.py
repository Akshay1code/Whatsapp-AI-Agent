from pymongo import ReturnDocument
from datetime import datetime, timedelta, timezone

from config.database import vector_jobs_collection


def enqueue_vector_index(message_id, conversation_id):
    vector_jobs_collection.update_one(
        {"message_id": message_id},
        {"$setOnInsert": {"message_id": message_id,
                           "conversation_id": conversation_id,
                           "created_at": datetime.now(timezone.utc),
                           "status": "pending"}},
        upsert=True,
    )


def claim_next_vector_job():
    stale_before = datetime.now(timezone.utc) - timedelta(minutes=5)
    return vector_jobs_collection.find_one_and_update(
        {"$or": [{"status": "pending"},
                  {"status": "processing", "started_at": {"$lt": stale_before}}]},
        {"$set": {"status": "processing", "started_at": datetime.now(timezone.utc)}},
        sort=[("created_at", 1)], return_document=ReturnDocument.AFTER,
    )


def finish_vector_job(job_id, status, error=None):
    owner = {"_id": job_id}
    if isinstance(job_id, dict):
        owner = {"_id": job_id["_id"], "started_at": job_id["started_at"], "status": "processing"}
    update = {"status": status, "finished_at": datetime.now(timezone.utc)}
    if error:
        update["error"] = type(error).__name__
    vector_jobs_collection.update_one(owner, {"$set": update})
