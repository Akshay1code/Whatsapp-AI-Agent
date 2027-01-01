import logging
from intelligence.retrieval.context_builder import redact
import threading

from pymongo import timeout
from pymongo.errors import ConnectionFailure, PyMongoError

from repositories.message_repository import get_message
from repositories.vector_job_repository import (claim_next_vector_job,
                                                finish_vector_job)
from repositories.vector_repository import upsert_message

logger = logging.getLogger(__name__)
INITIAL_RETRY_SECONDS = 1
MAX_RETRY_SECONDS = 30
MONGO_OPERATION_SECONDS = 10

MEDIA_TYPES = {"PHOTO", "VIDEO", "PHOTO_IN_ONCE", "VIDEO_IN_ONCE"}


def eligible_message(message):
    message_type = message.get("message_type")
    text = str(message.get("content") or "").strip()
    if not text or (message_type != "TEXT" and message_type not in MEDIA_TYPES):
        return False
    return redact(text) == text


def process_vector_job(job):
    with timeout(MONGO_OPERATION_SECONDS):
        message = get_message(job["message_id"])
    status = "skipped"
    if message and eligible_message(message):
        upsert_message(message)
        status = "complete"
    with timeout(MONGO_OPERATION_SECONDS):
        finish_vector_job(job, status)


def vector_worker_loop(stop_event=None, poll_seconds=1):
    stop = stop_event if stop_event is not None else threading.Event()
    retry_delay = INITIAL_RETRY_SECONDS
    while not stop.is_set():
        job = None
        try:
            with timeout(MONGO_OPERATION_SECONDS):
                job = claim_next_vector_job()
            if job:
                try:
                    process_vector_job(job)
                except PyMongoError:
                    # An interrupted write may have committed. Keep the lease
                    # so only the normal stale-job reclaim can retry the upsert.
                    raise
                except Exception as error:
                    logger.error("Vector job %s failed (%s)", job["_id"], type(error).__name__)
                    with timeout(MONGO_OPERATION_SECONDS):
                        finish_vector_job(job, "failed", error)
        except PyMongoError as error:
            if stop.is_set():
                break
            log = logger.warning if isinstance(error, ConnectionFailure) or error.timeout else logger.error
            operation = "process or finish job " + str(job["_id"]) if job else "claim a job"
            log("Vector worker could not %s (%s). Retrying after %ss",
                operation, type(error).__name__, retry_delay)
            stop.wait(retry_delay)
            retry_delay = min(retry_delay * 2, MAX_RETRY_SECONDS)
            continue
        retry_delay = INITIAL_RETRY_SECONDS
        if not job:
            stop.wait(poll_seconds)
    logger.info("Vector worker stopped")


def start_vector_worker():
    stop = threading.Event()
    thread = threading.Thread(target=vector_worker_loop, name="vector-index", args=(stop,), daemon=False)
    thread.stop_event = stop
    thread.start()
    return thread
