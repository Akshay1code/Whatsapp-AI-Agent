from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "backend"))

from intelligence.assistant_workflow import execute_tools
from services import assistant_service


def test_tool_execution_is_allowlisted_and_bounded(monkeypatch):
    calls = []

    class FakeTool:
        def invoke(self, args):
            calls.append(args)
            return {"source_message_ids": ["m1"]}

    monkeypatch.setattr("intelligence.assistant_workflow.TOOL_MAP", {"safe": FakeTool()})
    result = execute_tools({"planned_calls": [{"name": "safe", "arguments": {}}] * 10})
    assert len(calls) == 5
    assert result["source_message_ids"] == ["m1"]


def test_unknown_tools_are_not_executed(monkeypatch):
    monkeypatch.setattr("intelligence.assistant_workflow.TOOL_MAP", {})
    result = execute_tools({"planned_calls": [{"name": "os_shell", "arguments": {}}]})
    assert result["tools_used"] == []
    assert result["tool_results"] == []


def test_contact_resolution_normalizes_emoji_and_refuses_duplicate_name(monkeypatch):
    from bson import ObjectId
    from intelligence import assistant_workflow as module
    first, second = ObjectId(), ObjectId()
    class Conversations:
        def find(self, query, projection):
            return [
                {"_id": first, "display_name": "Atharva Bhangale 🙂"},
                {"_id": second, "display_name": "Atharva Bhangale"},
            ]
    monkeypatch.setattr(module.database, "conversations", Conversations())
    candidates, diagnostics = module.resolve_contact("Ask Atharva Bhangale")
    assert len(candidates) == 2
    assert diagnostics["candidate_count"] == 2
    assert diagnostics["duplicate_name"] is True


def test_assistant_session_result_is_persisted(monkeypatch):
    stored = []
    monkeypatch.setattr(assistant_service, "create_or_get_session", lambda session_id: None)
    monkeypatch.setattr(assistant_service, "append_session_messages",
                        lambda session_id, user, answer: stored.append((session_id, user, answer)))
    monkeypatch.setattr(assistant_service.assistant_workflow, "invoke", lambda state: {
        "answer": "Only the supplied records support this answer.",
        "tools_used": ["get_pending_commitments"],
        "source_message_ids": ["m1"],
    })
    result = assistant_service.chat("What is pending?", "session-1")
    assert result["session_id"] == "session-1"
    assert result["source_message_ids"] == ["m1"]
    assert stored[0][0] == "session-1"


def test_personal_message_query_without_evidence_uses_safe_fallback(monkeypatch):
    from intelligence import assistant_workflow as module
    monkeypatch.setattr(module, "build_owner_context", lambda *a, **k: {
        "blocks": [], "used_ids": [], "over_budget": False,
    })
    class ForbiddenModel:
        def model_copy(self, **kwargs):
            raise AssertionError("LLM should not run without evidence for a personal-history query")
    monkeypatch.setattr(module, "llm", ForbiddenModel())
    result = module.generate_answer({"query": "What should I tell TestContact about the message?",
                                     "route": "GENERAL_QUERY", "tool_results": []})
    assert result["validation_status"] == "SAFE_FALLBACK"
    assert "verified conversation context" in result["answer"]


def test_empty_partial_and_unrelated_tool_results_are_not_evidence(monkeypatch):
    from intelligence import assistant_workflow as module
    monkeypatch.setattr(module, "build_owner_context", lambda *a, **k: {
        "blocks": [], "used_ids": [], "over_budget": False,
    })
    class ForbiddenModel:
        def model_copy(self, **kwargs):
            raise AssertionError("No unsupported personal-history claim should reach inference")
    monkeypatch.setattr(module, "llm", ForbiddenModel())
    query = "What did TestContact say about Saturday?"
    for result in ([], {"status": "not_found"}, {"message": "", "source_message_ids": []},
                   {"other": [{"content": "irrelevant"}]}):
        outcome = module.generate_answer({"query": query, "route": "HISTORICAL_RETRIEVAL",
                                          "tool_results": [{"result": result}]})
        assert outcome["validation_status"] == "SAFE_FALLBACK"
        assert "never" not in outcome["answer"].casefold()


def test_verified_history_record_allows_grounded_answer(monkeypatch):
    from bson import ObjectId
    from config.database import database
    from intelligence import assistant_workflow as module
    monkeypatch.setattr(module, "build_owner_context", lambda *a, **k: {
        "blocks": [], "used_ids": [], "over_budget": False,
    })
    class Chain:
        def invoke(self, payload):
            return type("Response", (), {"content": "Saturday at 4 PM works."})()
    class LLM:
        def model_copy(self, **kwargs):
            return object()
    class Prompt:
        @property
        def first(self):
            return self
        def __or__(self, other):
            return Chain()
    monkeypatch.setattr(module, "llm", LLM())
    monkeypatch.setattr(module, "answer_chain", Prompt())
    conversation_id = ObjectId()
    message_id = database.messages.insert_one({"conversation_id": conversation_id,
        "content": "Saturday at 4 PM works", "message_type": "TEXT"}).inserted_id
    record = {"content": "Saturday at 4 PM works", "source_message_ids": [str(message_id)]}
    outcome = module.generate_answer({"query": "What did TestContact say about Saturday?",
                                      "route": "HISTORICAL_RETRIEVAL",
                                      "conversation_id": conversation_id,
                                      "tool_results": [{"result": {"messages": [record]}}]})
    assert outcome["validation_status"] == "ACCEPTED"
    unrelated_cid = ObjectId()
    unrelated_id = database.messages.insert_one({"conversation_id": unrelated_cid,
        "content": "Saturday is cancelled", "message_type": "TEXT"}).inserted_id
    unrelated = module.generate_answer({"query": "What did TestContact say about Saturday?",
        "route": "HISTORICAL_RETRIEVAL", "conversation_id": conversation_id,
        "tool_results": [{"result": {"messages": [{"content": "Saturday is cancelled",
            "source_message_ids": [str(unrelated_id)]}]}}]})
    assert unrelated["validation_status"] != "ACCEPTED"


def test_factual_recommendation_rejects_unsupported_claim():
    from intelligence.proposal_validation import validate_recommendation
    result = validate_recommendation("What did Sam say?", "Sam said the event never happened.",
                                     evidence="Sam said cricket starts at 4 PM.")
    assert not result.accepted
    assert result.status == "REVIEW_REQUIRED"
    grounded = validate_recommendation("What did Sam say?", "Sam said cricket starts at 4 PM.",
                                       evidence="Sam said cricket starts at 4 PM.")
    assert grounded.accepted
