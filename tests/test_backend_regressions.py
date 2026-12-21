from datetime import datetime, timedelta
from types import SimpleNamespace

import app
from config.database import database, create_indexes
from intelligence.assistant_workflow import execute_tools
from intelligence.communication_style import analyze_outgoing_style
from intelligence.retrieval.context_builder import build_budgeted_context, redact
from preprocessing.historical_importer import preview_chat, commit_preview
from repositories.batch_repository import create_batch, claim_next_batch, finish_batch
from repositories.buffer_repository import append_message, claim_flushable_buffer, recover_stale_buffers
from repositories.message_repository import insert_message
from services import message_analysis_service as worker, summary_service, memory_service, assistant_service


def test_private_routes(monkeypatch):
    monkeypatch.setattr(app, "WEBHOOK_TOKEN", "test")
    client = app.app.test_client()
    for rule in app.app.url_map.iter_rules():
        if rule.rule.startswith("/api/"):
            for method in rule.methods - {"HEAD", "OPTIONS"}:
                for headers in ({}, {"X-Webhook-Token": "bad"}):
                    assert client.open(rule.rule, method=method, headers=headers).status_code == 401


def test_block_mutation(monkeypatch):
    from intelligence.assistant_workflow import TOOL_MAP
    monkeypatch.setitem(TOOL_MAP, "generate_reply_draft", SimpleNamespace(invoke=lambda args: 1))
    assert not execute_tools({"planned_calls": [{"name": "generate_reply_draft",
                              "arguments": {"confirmed": True}}]})["tool_results"]


def test_shared_slot():
    lock = worker.INFERENCE_LOCK
    assert lock is memory_service.INFERENCE_LOCK is assistant_service.INFERENCE_LOCK
    with lock:
        assert not lock.acquire(blocking=False)


def test_budget_and_redaction():
    assert "hunter" not in redact('{"password": "hunter"}')
    assert "9876543210" not in redact("call +91 9876543210")
    _, metrics = build_budgeted_context([{"content": "x"*5000}], [], [], [], {})
    assert metrics["oversized"]


def test_mongo_recovery():
    create_indexes()
    old = datetime.utcnow() - timedelta(minutes=10)
    data = {"received_at": old, "message_type": "TEXT", "content": "hello"}
    first = insert_message("recovery", data)
    second = insert_message("recovery", data)
    append_message("recovery", first, old)
    worker.recover_pending()
    snapshot = claim_flushable_buffer()
    assert snapshot["flushing_message_ids"] == [first, second]
    for _ in range(2):
        database.conversation_buffers.update_one({"conversation_id": "recovery"},
                                                 {"$set": {"flush_started_at": old}})
        recover_stale_buffers()
        snapshot = claim_flushable_buffer()
        create_batch(snapshot)
    assert database.analysis_batches.count_documents({"conversation_id": "recovery"}) == 1
    stale = claim_next_batch()
    database.analysis_batches.update_one({"_id": stale["_id"]}, {"$set": {"lease_until": old}})
    fresh = claim_next_batch()
    finish_batch(fresh, "COMPLETED")
    finish_batch(stale, "FAILED", ValueError("secret"))
    assert database.analysis_batches.find_one({"_id": stale["_id"]})["status"] == "COMPLETED"


def test_mongo_import():
    create_indexes()
    preview = preview_chat("2026-01-01, 09:00 - Me: Kal please\n\U0001f601\n2026-01-01, 09:02 - Sam: Hi", ["Me"])
    for name in ("Sam", "Sam2"):
        args = (preview, "PERSONAL", name, "synthetic.txt")
        assert commit_preview(*args, confirmed=True)["inserted"] == 2
        assert commit_preview(*args, confirmed=True)["duplicates"] == 2
        cid = database.conversations.find_one({"conversation_name": name})["_id"]
        rows = list(database.messages.find({"conversation_id": cid}))
        assert len(rows) == 2
        assert all(row["capture_provenance"]["source"] == "whatsapp_export" for row in rows)
        assert all(row["record_kind"] == "historical_import" and row["outgoing_verified"] is False for row in rows)
        assert database.conversations.find_one({"_id": cid})["context_completeness"] == "UNKNOWN"
        assert analyze_outgoing_style(rows)["emoji_usage"]


def test_mongo_summary_checkpoint(monkeypatch):
    monkeypatch.setattr(summary_service, "SUMMARY_INTERVAL_SECONDS", 0)
    calls = []
    def summarize(data):
        calls.append(data["context"])
        return SimpleNamespace(summary="inferred")
    monkeypatch.setattr(summary_service, "summary_chain", SimpleNamespace(invoke=summarize))
    for i in range(13):
        database.messages.insert_one(dict(conversation_id="summary", received_at=datetime.utcnow(), content=f"msg{i}"))
        if i >= 11:
            summary_service.summarize_if_due("summary")
    summary_service.summarize_if_due("summary")
    assert len(calls) == 2 and "msg0" not in calls[1] and "msg2" in calls[1]

def test_memory_sources(monkeypatch):
    from intelligence.memory_extraction import ExtractedMemory
    docs = [{"_id": i, "conversation_id": "test", "received_at": datetime.utcnow(),
             "content": f"text{i}"} for i in range(2)]
    monkeypatch.setattr(memory_service, "get_message", lambda key: docs[key])
    def extract(context):
        assert "text0" in context and "text1" in context
        return SimpleNamespace(memories=[ExtractedMemory(memory_type="FACT", content="example",
                               verification_status="VERIFIED", source_message_ids=["fake"])])
    monkeypatch.setattr(memory_service, "extract_memories", extract)
    monkeypatch.setattr(memory_service, "finish_memory_job", lambda *args: None)
    memory_service.process_memory_job({"message_id": 1, "message_ids": [0,1], "conversation_id": "test"})
    result = database.agent_memories.find_one({"conversation_id": "test"})
    assert result["verification_status"] == "INFERRED"
    assert result["source_message_ids"] == ["0", "1"]


def test_shutdown(monkeypatch):
    import services.vector_index_service as vector
    monkeypatch.setattr(worker, "recover_pending", lambda: None)
    monkeypatch.setattr(worker, "flush_one_buffer", lambda: None)
    monkeypatch.setattr(worker, "claim_next_batch", lambda: None)
    monkeypatch.setattr(memory_service, "summarize_if_due", lambda cid: None)
    monkeypatch.setattr(vector, "claim_next_vector_job", lambda: None)
    for start in (worker.start_worker, memory_service.start_memory_worker, app.start_vector_worker):
        thread = start()
        thread.stop_event.set()
        thread.join(timeout=10)
        assert not thread.is_alive()

def test_hybrid_cutoff_and_isolation(monkeypatch):
    from intelligence.retrieval import context_retriever as retrieval
    now = datetime.utcnow()
    current = dict(_id=8, conversation_id="a", received_at=now, content="Kitne baje?")
    good = dict(current, _id=1, content="Kal cricket khelenge.")
    candidates = [good, dict(good, _id=9), dict(good, _id=2, conversation_id="b"), current]
    queries = []
    monkeypatch.setattr(retrieval, "get_history_before", lambda *args: [good])
    monkeypatch.setattr(retrieval, "semantic_search", lambda q,*args: queries.append(q) or candidates)
    monkeypatch.setattr(retrieval, "search_keyword_messages", lambda *args: candidates)
    results, ids = retrieval.retrieve_batch_context([current])
    assert ids == ["1"] and len(results) == 1
    assert queries[0] == "Kitne baje?" and "cricket" in queries[1]


def test_safe_chat_boundary(monkeypatch):
    from intelligence.llm import ChatOllama, llm
    from langchain_core.messages import HumanMessage
    seen = []
    def capture(self, messages, **kwargs):
        seen.extend(m.content for m in messages)
        return SimpleNamespace(generations=[])
    monkeypatch.setattr(ChatOllama, "_generate", capture)
    llm._generate([HumanMessage(content="password is hunter2 and foo@bar.org")])
    assert "hunter2" not in seen[0] and "foo@" not in seen[0]


def test_short_date():
    assert preview_chat("23/11/25, 5:12 PM - Me: hi", ["Me"])["message_count"] == 1
