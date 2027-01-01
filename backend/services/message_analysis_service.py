import threading
import time
from time import perf_counter
from datetime import datetime, timedelta, timezone

from intelligence.workflow import run_batch, workflow
from intelligence.decision_engine import is_sensitive
# Backward-compatible exports used by existing callers/tests.
from intelligence.retrieval.context_builder import build_context, redact
from repositories.memory_job_repository import enqueue_memory_job
from repositories.reply_draft_repository import expire_drafts
from repositories.analysis_repository import claim_next_job, finish_job
from repositories.batch_repository import (claim_next_batch, create_batch, finish_batch,
                                            record_batch_metrics)
from repositories.buffer_repository import (claim_flushable_buffer,
                                             clear_flushed_messages,
                                             recover_stale_buffers)
from repositories.message_repository import get_message

from services.inference_control import INFERENCE_LOCK


from config.database import messages_collection, analysis_batches_collection
from repositories.buffer_repository import append_message
from repositories.vector_job_repository import enqueue_vector_index
from intelligence.llm import timing


def recover_pending():
    from repositories.notification_dedup_repository import recover_pending_captures
    from repositories.notification_snapshot_repository import recover_pending_snapshots
    recover_pending_captures()
    recover_pending_snapshots()
    # Only the analysis worker drains the durable inbox.
    for message in messages_collection.find({"pending_buffer": True}).sort([("received_at", 1), ("_id", 1)]).limit(100):
        key = message["_id"]
        conversation = message["conversation_id"]
        enqueue_vector_index(key, conversation)
        if not analysis_batches_collection.find_one({"message_ids": key}, {"_id": 1}):
            append_message(conversation, key, message["received_at"],
                           (message.get("device_notification") or {}).get("notification_key"))
        messages_collection.update_one({"_id": key}, {"$unset": {"pending_buffer": ""}})


def flush_one_buffer():
    buffer = claim_flushable_buffer()
    if not buffer:
        return False
    message_ids = buffer.get("flushing_message_ids") or buffer.get("message_ids")
    if not message_ids:
        return False
    create_batch(buffer)
    clear_flushed_messages(buffer["conversation_id"], message_ids)
    return True


def process_batch(batch):
    started = perf_counter()
    claimed = datetime.now(timezone.utc)
    timing.seconds = 0
    identity = batch if "attempts" in batch else batch["batch_id"]
    messages = [get_message(message_id) for message_id in batch.get("message_ids", [])]
    messages = [message for message in messages if message]
    if not messages or len(messages) != len(batch["message_ids"]) or any(
            m["conversation_id"] != batch.get("conversation_id", m["conversation_id"]) for m in messages):
        finish_batch(identity, "MANUAL_REVIEW", review_reason="Batch source messages could not be verified",
                     review_code="BATCH_SOURCE_IDENTITY")
        return
    messages.sort(key=lambda item: (item.get("notification_at", item.get("received_at")),
                                    item.get("received_at"), str(item.get("_id"))))
    eligible = [message for message in messages
                if message.get("message_type") == "TEXT" and
                str(message.get("content") or "").strip() and
                not is_sensitive(message.get("content"))]
    from repositories.analysis_repository import save_skip
    for item in messages:
        if item not in eligible and "attempts" in batch:
            save_skip(item)
            from config.buffer_settings import ENABLE_STAGE2_ATTENTION
            if ENABLE_STAGE2_ATTENTION:
                from services.attention_service import contains_sensitive_request, record
                if contains_sensitive_request(item):
                    # Sensitive content stays outside LLM inference. The
                    # deterministic security-review recommendation still gets
                    # a source link and remains non-authorizing.
                    record(item, None)
    if not eligible:
        finish_batch(identity, "COMPLETED")
        return
    if len(eligible) != len(messages):
        eligible = [dict(item, auto_capture_eligible=False) for item in eligible]
    try:
        with INFERENCE_LOCK:
            result = run_batch(eligible, batch["batch_id"])
        latest = eligible[-1]
        if result.get("context_requirement") != "NOT_REQUIRED" and result.get("decision") != "IGNORE":
            enqueue_memory_job(latest["_id"], latest["conversation_id"],
                               [item["_id"] for item in eligible])
        finished = perf_counter()
        created_at = batch.get("created_at")
        try:
            record_batch_metrics(identity, {
                "context": result.get("context_metrics", {}),
                "batch_message_count": len(eligible),
                "total_processing_seconds": round(finished - started, 4),
                "queue_wait_seconds": round((claimed - created_at.replace(tzinfo=timezone.utc)).total_seconds(), 4)
                if created_at else None,
                "llm_inference_seconds": round(timing.seconds, 4),
            })
        except Exception:
            # Observability must never turn a successful analysis into a retry.
            pass
        status = "MANUAL_REVIEW" if result.get("approval_status") == "MANUAL_REVIEW" else "COMPLETED"
        finish_batch(identity, status)
    except OverflowError:
        finish_batch(identity, "MANUAL_REVIEW", review_reason="Prompt exceeded its budget or model output was incomplete",
                     review_code="INFERENCE_LIMIT")
    except Exception as exc:
        finish_batch(identity, "FAILED", exc)


def process_job(job):
    message = get_message(job["message_id"])
    if not message:
        finish_job(job, "failed", "message was not found")
        return
    if (not message.get("conversation_id") or
            message.get("conversation_id") != job.get("conversation_id")):
        finish_job(job, "manual_review", "conversation identity mismatch")
        return
    try:
        with INFERENCE_LOCK:
            result = workflow.invoke({
                "message_id": message["_id"],
                "conversation_id": message["conversation_id"],
                "sender_name": message.get("sender_name"),
                "message": message, "errors": [],
            })
        enqueue_memory_job(message["_id"], message["conversation_id"])
        status = "manual_review" if result.get("approval_status") == "MANUAL_REVIEW" else "complete"
        finish_job(job, status)
    except Exception as exc:
        finish_job(job, "failed", exc)


def renew_batch_lease(batch, done):
    from repositories.batch_repository import owner
    from pymongo.errors import PyMongoError
    while not done.wait(60):
        try:
            updated = analysis_batches_collection.update_one(
                owner(batch), {"$set": {"lease_until": datetime.now(timezone.utc) + timedelta(minutes=5)}})
            if not updated.matched_count:
                return
        except PyMongoError:
            continue


def worker_loop(stop_event=None, poll_seconds=1):
    last_expiry_check = 0
    while not stop_event or not stop_event.is_set():
        if time.time() - last_expiry_check > 60:
            try:
                from services.reminders import tick
                tick()
                expire_drafts(datetime.now(timezone.utc) - timedelta(hours=24))
            except Exception:
                pass
            last_expiry_check = time.time()
        try:
            recover_pending()
            recover_stale_buffers()
            flush_one_buffer()
        except Exception:
            pass
        batch = claim_next_batch()
        if batch:
            done = threading.Event()
            heartbeat = threading.Thread(target=renew_batch_lease, args=(batch, done), daemon=True)
            heartbeat.start()
            try:
                process_batch(batch)
            except Exception as exc:
                finish_batch(batch, "FAILED", exc)
            finally:
                done.set()
            continue
        job = claim_next_job()
        if not job:
            time.sleep(poll_seconds)
            continue
        try:
            process_job(job)
        except Exception as exc:
            finish_job(job, "failed", exc)


def start_worker():
    stop = threading.Event()
    thread = threading.Thread(target=worker_loop, name="message-analysis", args=(stop,), daemon=False)
    thread.stop_event = stop
    thread.start()
    return thread
