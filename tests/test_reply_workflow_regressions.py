from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from bson import ObjectId

from config.database import database as db
from intelligence import reply_generation as replies, workflow as flow
from intelligence.retrieval.context_builder import build_context_sections
from repositories.batch_repository import create_batch
from services import message_analysis_service as worker
from test_outbox import PHONE, USER, client


def plan(reply="", *, needs_history=False, context_kind="PUBLIC_OR_SELF_CONTAINED"):
    return replies.ConversationPlan(intent="QUESTION", category="Casual", formality="INFORMAL",
                                    priority="LOW", requires_reply=True, needs_history=needs_history,
                                    context_kind=context_kind, reply=reply)


@pytest.mark.parametrize("question,answer", [
    ("What do you mean by Claude?", "Claude is an AI assistant."),
    ("What do u mean by VS Code?", "VS Code is a source editor."),
])
def test_public_questions_route_and_validate(monkeypatch, question, answer):
    monkeypatch.setattr(replies, "reason_batch", lambda *_: plan(answer))
    state = {"message": {"content": question}, "conversation_id": ObjectId()}
    routing = flow.retrieve_context_node(state)
    assert routing["context_requirement"] == "NOT_REQUIRED"
    assert not routing["retrieval_occurred"]
    assert flow.generate_reply_node({**state, **routing})["generated_reply"] == answer


def test_conversational_clarification_uses_recent_history(monkeypatch):
    from repositories import message_repository
    monkeypatch.setattr(replies, "reason_batch", lambda *_: plan(
        needs_history=True, context_kind="CONVERSATIONAL_CLARIFICATION"))
    recent = {"_id": ObjectId(), "content": "The meetup moved to Tuesday."}
    lookup = Mock(return_value=[recent])
    monkeypatch.setattr(message_repository, "get_history_before", lookup)
    state = {"message": {"_id": ObjectId(), "content": "What did you mean by that?",
                         "received_at": datetime.now(timezone.utc)}, "conversation_id": ObjectId()}
    route = flow.retrieve_context_node(state)
    assert route["context_requirement"] == "UNCERTAIN"
    assert route["grounding_context"].evidence == [recent["content"]]
    lookup.assert_called_once()


def test_attention_notice_does_not_replace_structured_evidence(monkeypatch):
    monkeypatch.setattr(flow, "ENABLE_STAGE2_ATTENTION", True)
    monkeypatch.setattr(replies, "reason_batch", lambda *_: plan(
        needs_history=True, context_kind="PRIVATE_HISTORY"))
    history = {"_id": ObjectId(), "content": "The meetup moved to Tuesday."}
    monkeypatch.setattr(flow, "retrieve_context", lambda *_: ([history], [str(history["_id"])]))
    state = {"message": {"_id": ObjectId(), "content": "When is our meetup?",
                         "received_at": datetime.now(timezone.utc)}, "conversation_id": ObjectId()}
    route = flow.retrieve_context_node(state)
    assert route["conversation_context"].startswith("Capture completeness: INCOMPLETE.")
    assert route["grounding_context"].evidence == [history["content"]]


@pytest.mark.parametrize("supported", [True, False])
def test_private_reply_requires_actual_evidence(monkeypatch, supported):
    fact = "The meetup moved to Tuesday."
    timestamp = datetime.now(timezone.utc)
    source = {"_id": ObjectId(), "content": fact, "received_at": timestamp}
    profile = {"user_verified": True, "preferred_language": "English"}
    context, _ = build_context_sections([], [], [source] if supported else [],
                                        [{"content": fact}], profile)
    assert context.render().startswith("Preferences:")
    candidate = replies.ReplyDraft(evidence=fact, needs_review=False, reply=fact)
    invoke = Mock(return_value=candidate)
    monkeypatch.setattr(replies, "reply_chain", SimpleNamespace(invoke=invoke))
    result = flow.generate_reply_node({
        "message": {"content": "What did you decide about our meetup?"},
        "message_analysis": SimpleNamespace(intent="QUESTION"),
        "context_requirement": "REQUIRED",
        "conversation_plan": plan(needs_history=True, context_kind="PRIVATE_HISTORY"),
        "grounding_context": context,
    })
    if supported:
        assert result["generated_reply"] == fact
        assert "Relevant history:" in invoke.call_args.args[0]["context"]
    else:
        assert result["validation_rejection_reason"] == "UNSUPPORTED_PRIVATE_ANSWER"
        assert "generated_reply" not in result
        invoke.assert_not_called()


@pytest.mark.parametrize("candidate,retry,expected", [
    ("Answer: VS Code is an editor.", "VS Code is an editor.", "PUBLIC_UNSAFE_PATTERN"),
    ("Answer: VS Code is an editor.", "Here's a source editor.", "PUBLIC_UNSAFE_PATTERN"),
    ("Answer: VS Code is an editor.", "What is VS Code?", "PUBLIC_ECHO"),
    ("The password is example.", None, "PUBLIC_REDACTION_REQUIRED"),
])
def test_public_validation_and_single_retry(monkeypatch, candidate, retry, expected):
    model = Mock(return_value=plan(retry or ""))
    monkeypatch.setattr(replies, "reason_batch", model)
    result = flow.generate_reply_node({"message": {"content": "What is VS Code?"},
                                       "context_requirement": "NOT_REQUIRED",
                                       "conversation_plan": plan(candidate)})
    assert result["validation_rejection_reason"] == expected
    assert model.call_count == int(retry is not None)
    if retry == "VS Code is an editor.":
        assert result["generated_reply"] == retry
        assert candidate not in str(model.call_args)
    else:
        assert result["approval_status"] == "MANUAL_REVIEW"
        assert "generated_reply" not in result


@pytest.mark.parametrize("outcome", ["draft", "unsafe", "budget"])
def test_batch_outcome_visible_in_dashboard_and_approvals(client, monkeypatch, outcome):
    monkeypatch.setattr(replies, "reason_batch", lambda *_: plan(
        "Claude is an AI assistant." if outcome == "draft" else "The password is example."))
    if outcome == "budget":
        monkeypatch.setattr(replies, "reason_batch", Mock(side_effect=OverflowError))
    capture = client.post("/api/notification", headers=PHONE,
                          json={"sender": "Synthetic", "message": "What is Claude?",
                                "recipient_reference": str(ObjectId()), "event_id": str(ObjectId())}).json
    mid, cid = ObjectId(capture["message_id"]), ObjectId(capture["conversation_id"])
    batch = create_batch({"conversation_id": cid, "message_ids": [mid]})
    db.analysis_batches.update_one({"_id": batch["_id"]}, {"$set": {"status": "PROCESSING", "attempts": 1}})
    worker.process_batch(dict(batch, status="PROCESSING", attempts=1))
    approvals = client.get("/api/reply-drafts/history", headers=USER).json["items"]
    dashboard = client.get("/api/dashboard", headers=USER).json
    row = next(item for item in dashboard["message_batches"] if item["_id"] == str(batch["_id"]))
    if outcome == "draft":
        assert row["draft_approval_status"] == "PENDING_APPROVAL"
        assert any(draft["message_id"] == str(mid) for draft in approvals)
    else:
        assert row["status"] == "MANUAL_REVIEW"
        if outcome == "budget":
            assert row["review_code"] == "INFERENCE_LIMIT"
            assert row["review_reason"] == "Prompt exceeded its budget or model output was incomplete"
        else:
            assert row["review_code"] == "PUBLIC_REDACTION_REQUIRED"
            assert row["review_reason"] == "Public answer withheld for review"
        assert row["reply"] is None
        assert not db.reply_drafts.find_one({"message_id": mid})
        assert not any(draft["message_id"] == str(mid) for draft in approvals)
