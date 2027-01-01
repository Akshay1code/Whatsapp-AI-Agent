from datetime import datetime, timedelta, timezone

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from config.database import analysis_batches_collection

MAX_ATTEMPTS = 3


def create_batch(buffer_document):
    message_ids = list(buffer_document.get("flushing_message_ids") or buffer_document.get("message_ids", []))
    conversation_id = buffer_document["conversation_id"]
    while message_ids:
        batch_id = f"{conversation_id}:{','.join(str(item) for item in message_ids)}"
        existing = analysis_batches_collection.find_one({"batch_id": batch_id})
        if existing:
            return existing
        assigned = {item for batch in analysis_batches_collection.find(
            {"message_ids": {"$in": message_ids}}, {"message_ids": 1}) for item in batch["message_ids"]}
        if assigned:
            message_ids = [item for item in message_ids if item not in assigned]
            continue
        batch = {"batch_id": batch_id, "conversation_id": conversation_id, "message_ids": message_ids,
                 "notification_key": buffer_document.get("notification_key"),
                 "inbox_batch": True, "status": "PENDING", "attempts": 0,
                 "created_at": datetime.now(timezone.utc)}
        try:
            analysis_batches_collection.insert_one(batch)
        except DuplicateKeyError:
            # A concurrent flush may have assigned some of these messages.
            continue
        return batch
    return None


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


def finish_batch(batch_id, status, error=None, *, review_reason=None, review_code=None):
    update = {"status": status, "finished_at": datetime.now(timezone.utc)}
    if review_reason:
        update.update(review_reason=review_reason, review_code=review_code)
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
