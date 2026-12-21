import threading
import time

from intelligence.memory_extraction import extract_memories
from intelligence.retrieval.context_builder import build_context
from repositories.memory_job_repository import claim_memory_job, finish_memory_job
from repositories.memory_repository import upsert_memory
from repositories.message_repository import get_message
from services.inference_control import INFERENCE_LOCK
from services.summary_service import summarize_if_due


def process_memory_job(job):
    messages = [get_message(message_id) for message_id in job.get("message_ids", [job["message_id"]])]
    messages = [message for message in messages if message]
    if not messages:
        finish_memory_job(job, "skipped")
        return
    messages.sort(key=lambda item: (item.get("received_at"), str(item.get("_id"))))
    if any(m["conversation_id"] != job["conversation_id"] for m in messages):
        raise ValueError("Memory conversation mismatch")
    context = build_context(messages)
    with INFERENCE_LOCK:
        result = extract_memories(context)
    for memory in result.memories:
        values = memory.model_dump()
        values["verification_status"] = "INFERRED"
        values["source_message_ids"] = [
            str(item["_id"]) for item in messages]
        from services.reminders import from_memory
        from_memory(upsert_memory(messages[-1]["conversation_id"], values))
    finish_memory_job(job, "complete")


def memory_worker_loop(stop_event=None, poll_seconds=1):
    from config.database import messages_collection
    from config.buffer_settings import SUMMARY_INTERVAL_SECONDS
    next_scan = 0
    pending = []
    while not stop_event or not stop_event.is_set():
        job = claim_memory_job()
        if not job:
            if not pending and time.monotonic() >= next_scan:
                pending = messages_collection.distinct("conversation_id")
                next_scan = time.monotonic() + max(30, SUMMARY_INTERVAL_SECONDS)
            if pending:
                try:
                    with INFERENCE_LOCK:
                        summarize_if_due(pending.pop())
                except Exception as error:
                    import logging
                    logging.warning("Summary deferred (%s)", type(error).__name__)
            time.sleep(poll_seconds)
            continue
        try:
            process_memory_job(job)
        except Exception as exc:
            finish_memory_job(job, "failed", exc)


def start_memory_worker():
    stop = threading.Event()
    thread = threading.Thread(target=memory_worker_loop, name="memory-extraction", args=(stop,), daemon=False)
    thread.stop_event = stop
    thread.start()
    return thread
