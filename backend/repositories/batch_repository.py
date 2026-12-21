from datetime import datetime, timedelta, timezone

from pymongo import ReturnDocument

from config.database import analysis_batches_collection

MAX_ATTEMPTS = 3


def create_batch(buffer_document):
    message_ids = list(buffer_document.get("flushing_message_ids") or buffer_document.get("message_ids", []))
    batch_id = f"{buffer_document['conversation_id']}:{','.join(str(item) for item in message_ids)}"
    now = datetime.now(timezone.utc)
    analysis_batches_collection.update_one(
        {"batch_id": batch_id},
        {"$setOnInsert": {"batch_id": batch_id,
                           "conversation_id": buffer_document["conversation_id"],
                           "message_ids": message_ids,
                           "status": "PENDING", "attempts": 0,
                           "created_at": now}}, upsert=True,
    )
    return analysis_batches_collection.find_one({"batch_id": batch_id})


def claim_next_batch():
    now = datetime.now(timezone.utc)
    stale = now
    return analysis_batches_collection.find_one_and_update(
        {"$or": [
            {"status": "PENDING", "$or": [{"next_retry_at": {"$exists": False}},
                                               {"next_retry_at": {"$lte": now}}]},
            {"status": "PROCESSING", "lease_until": {"$lt": stale}},
        ]},
        {"$set": {"status": "PROCESSING", "lease_until": now + timedelta(minutes=5)},
         "$inc": {"attempts": 1}},
        sort=[("created_at", 1)], return_document=ReturnDocument.AFTER,
    )


def owner(batch):
    if isinstance(batch, dict):
        return {"batch_id": batch["batch_id"], "status": "PROCESSING",
                "attempts": batch["attempts"]}
    return {"batch_id": batch}


def finish_batch(batch_id, status, error=None):
    update = {"status": status, "finished_at": datetime.now(timezone.utc)}
    if error:
        update["error"] = type(error).__name__
        batch = analysis_batches_collection.find_one(owner(batch_id)) or {}
        attempts = int(batch.get("attempts", 1))
        if attempts < MAX_ATTEMPTS:
            update["status"] = "PENDING"
            update["next_retry_at"] = datetime.now(timezone.utc) + timedelta(seconds=2 ** attempts)
    analysis_batches_collection.update_one(owner(batch_id), {"$set": update})


def record_batch_metrics(batch_id, metrics):
    analysis_batches_collection.update_one(owner(batch_id), {"$set": {"metrics": metrics}})


def batch_stats():
    return {status.lower() + "_batches": analysis_batches_collection.count_documents({"status": status})
            for status in ("PENDING", "PROCESSING", "COMPLETED", "FAILED", "MANUAL_REVIEW")}
