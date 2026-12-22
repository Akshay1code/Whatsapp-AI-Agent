from datetime import datetime, timedelta, timezone

from pymongo import ReturnDocument

from config.database import analysis_jobs_collection, message_analysis_collection


def enqueue_analysis(message_id, conversation_id):
    analysis_jobs_collection.update_one(
        {"message_id": message_id},
        {"$setOnInsert": {"message_id": message_id, "conversation_id": conversation_id,
                           "status": "pending", "created_at": datetime.now(timezone.utc),
                           "attempts": 0}},
        upsert=True,
    )


MAX_ATTEMPTS = 3


def claim_next_job():
    stale_before = datetime.now(timezone.utc) - timedelta(minutes=5)
    return analysis_jobs_collection.find_one_and_update(
        {"$or": [{"status": "pending", "$or": [{"retry_at": {"$exists": False}},
                                                   {"retry_at": {"$lte": datetime.now(timezone.utc)}}]},
                  {"status": "processing", "started_at": {"$lt": stale_before}}]},
        {"$set": {"status": "processing", "started_at": datetime.now(timezone.utc)},
         "$inc": {"attempts": 1}},
        sort=[("created_at", 1)], return_document=ReturnDocument.AFTER,
    )


def finish_job(job_id, status, error=None):
    owner = {"_id": job_id}
    if isinstance(job_id, dict):
        owner = {"_id": job_id["_id"], "started_at": job_id["started_at"], "status": "processing"}
    update = {"status": status, "finished_at": datetime.now(timezone.utc)}
    if error:
        update["error"] = type(error).__name__
        job = analysis_jobs_collection.find_one(owner, {"attempts": 1}) or {}
        attempts = int(job.get("attempts", 1))
        if attempts < MAX_ATTEMPTS:
            update["status"] = "pending"
            update["retry_at"] = datetime.now(timezone.utc) + timedelta(seconds=2 ** attempts)
    analysis_jobs_collection.update_one(owner, {"$set": update})


def save_analysis(message_id, conversation_id, analysis, source_message_ids=None,
                  model_name=None, review_reason=None, decision=None, reason=None, incoming_ids=None,
                  semantic_attention=None, batch_id=None, approval_status=None):
    message_analysis_collection.update_one(
        {"message_id": message_id},
        {"$setOnInsert": {"message_id": message_id, "conversation_id": conversation_id,
                   "analysis": analysis.model_dump(), "incoming_ids": incoming_ids or [message_id],
                   "source_message_ids": source_message_ids or [],
                   "model_name": model_name, "decision": decision, "decision_reason": reason,
                   "batch_id": batch_id, "approval_status": approval_status,
                   **({"semantic_attention": semantic_attention} if semantic_attention else {}),
                   **({"review_reason": review_reason} if review_reason else {}),
                   "analysis_timestamp": datetime.now(timezone.utc),
                   "created_at": datetime.now(timezone.utc)}},
        upsert=True,
    )


def save_skip(item):
    message_analysis_collection.update_one(
        {"message_id": item["_id"]},
        {"$setOnInsert": {"conversation_id": item["conversation_id"], "message_id": item["_id"],
                          "decision": "IGNORE", "decision_reason": "Ineligible or sensitive notification",
                          "analysis_timestamp": datetime.now(timezone.utc)}}, upsert=True)
