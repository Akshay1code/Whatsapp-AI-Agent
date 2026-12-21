import re
import threading
import time

from repositories.message_repository import get_message
from repositories.vector_job_repository import (claim_next_vector_job,
                                                finish_vector_job)
from repositories.vector_repository import upsert_message

SECRET_PATTERNS = [
    re.compile(r"\b\d{4,8}\b"),
    re.compile(r"(?i)\b(otp|password|passwd|token|secret|api[_ -]?key|credential)\b"),
]
MEDIA_TYPES = {"PHOTO", "VIDEO", "PHOTO_IN_ONCE", "VIDEO_IN_ONCE"}


def eligible_message(message):
    message_type = message.get("message_type")
    text = str(message.get("content") or "").strip()
    if not text or (message_type != "TEXT" and message_type not in MEDIA_TYPES):
        return False
    return not any(pattern.search(text) for pattern in SECRET_PATTERNS)


def process_vector_job(job):
    message = get_message(job["message_id"])
    if not message or not eligible_message(message):
        finish_vector_job(job, "skipped")
        return
    upsert_message(message)
    finish_vector_job(job, "complete")


def vector_worker_loop(stop_event=None, poll_seconds=1):
    while not stop_event or not stop_event.is_set():
        job = claim_next_vector_job()
        if not job:
            time.sleep(poll_seconds)
            continue
        try:
            process_vector_job(job)
        except Exception as exc:
            finish_vector_job(job, "failed", exc)


def start_vector_worker():
    stop = threading.Event()
    thread = threading.Thread(target=vector_worker_loop, name="vector-index", args=(stop,), daemon=False)
    thread.stop_event = stop
    thread.start()
    return thread
