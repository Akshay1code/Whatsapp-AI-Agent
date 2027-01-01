from datetime import datetime, timedelta, timezone

from bson import ObjectId
from pymongo.errors import AutoReconnect, OperationFailure, _OperationCancelled

from repositories.vector_job_repository import claim_next_vector_job, enqueue_vector_index, finish_vector_job
from services import vector_index_service as worker


class StopDuringWait:
    def __init__(self, count):
        self.count = count
        self.delays = []

    def is_set(self):
        return len(self.delays) >= self.count

    def wait(self, delay):
        self.delays.append(delay)
        return self.is_set()


def test_backoff_caps_recovers_and_resets(monkeypatch, caplog):
    outcomes = iter([_OperationCancelled("private details")] * 7 + [None, OperationFailure("private details")])

    def claim():
        outcome = next(outcomes)
        if outcome:
            raise outcome

    monkeypatch.setattr(worker, "claim_next_vector_job", claim)
    stop = StopDuringWait(9)
    worker.vector_worker_loop(stop, poll_seconds=0.25)
    assert stop.delays == [1, 2, 4, 8, 16, 30, 30, 0.25, 1]
    assert "_OperationCancelled" in caplog.text and "OperationFailure" in caplog.text
    assert "private details" not in caplog.text


def test_uncertain_completion_preserves_lease_and_replays_upsert(monkeypatch):
    # The worker claims the oldest pending job across the entire collection.
    from repositories import vector_job_repository
    vector_jobs_collection = vector_job_repository.vector_jobs_collection.database["lease_test_jobs"]
    vector_jobs_collection.create_index("message_id", unique=True)
    monkeypatch.setattr(vector_job_repository, "vector_jobs_collection", vector_jobs_collection)
    mid, cid = ObjectId(), ObjectId()
    enqueue_vector_index(mid, cid)
    enqueue_vector_index(mid, cid)
    indexed = []
    monkeypatch.setattr(worker, "get_message", lambda mid: {"_id": mid, "content": "hello", "message_type": "TEXT"})
    monkeypatch.setattr(worker, "upsert_message", lambda message: indexed.append(str(message["_id"])))
    attempted = []

    def interrupted_finish(job, status, error=None):
        attempted.append(status)
        raise AutoReconnect("unacknowledged completion")

    with monkeypatch.context() as patch:
        patch.setattr(worker, "finish_vector_job", interrupted_finish)
        worker.vector_worker_loop(StopDuringWait(1))
    assert attempted == ["complete"]
    leased = vector_jobs_collection.find_one({"message_id": mid})
    assert leased["status"] == "processing"
    assert claim_next_vector_job() is None

    vector_jobs_collection.update_one({"_id": leased["_id"]}, {"$set": {
        "started_at": datetime.now(timezone.utc) - timedelta(minutes=6)}})
    retry = claim_next_vector_job()
    finish_vector_job(leased, "failed")
    worker.process_vector_job(retry)
    assert indexed == [str(mid), str(mid)]
    assert vector_jobs_collection.count_documents({"message_id": mid, "status": "complete"}) == 1


def test_shutdown_interrupts_backoff(monkeypatch):
    from threading import Event

    claiming = Event()

    def cancelled():
        claiming.set()
        raise _OperationCancelled("interrupted")

    monkeypatch.setattr(worker, "claim_next_vector_job", cancelled)
    monkeypatch.setattr(worker, "INITIAL_RETRY_SECONDS", 30)
    thread = worker.start_vector_worker()
    try:
        assert claiming.wait(2)
    finally:
        thread.stop_event.set()
        thread.join(timeout=2)
    assert not thread.is_alive()
