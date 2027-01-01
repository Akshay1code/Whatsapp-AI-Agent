import pytest

from intelligence import reply_generation as replies
from intelligence import workflow
from intelligence.prompts import EXAMPLES
from intelligence.retrieval.context_builder import build_budgeted_context
from intelligence.schemas import ClassifiedBatch
from score_quality import load


def candidate(text, evidence="The concert starts at seven.", review=False):
    return replies.ReplyDraft(reply=text, evidence=evidence, needs_review=review)


@pytest.mark.parametrize("text", [
    "", "   ", "!!!", "When does it start?", "When does it start? Seven.",
    "Reply: Seven.", "I should reply seven.", "The concert starts at nine.",
    "I’ll be there at seven.", "Seven.\n<analysis>draft</analysis>", "Seven. Idiot.",
    "Seven. OTP 123456", "Seven.\x00", "Seven. https://example.com", "At 6",
])
def test_reject_unsafe_drafts(text):
    draft = candidate(text)
    assert replies.validate_reply(draft, "When does it start?", draft.evidence) is None


def test_grounding():
    draft = candidate("At seven.")
    assert replies.validate_reply(draft, "When?", draft.evidence) == "At seven."
    assert not replies.validate_reply(draft, "When?", "No date set.")
    assert not replies.validate_reply(candidate("Seven.", review=True), "When?", draft.evidence)
    assert not replies.validate_reply({"text": "Seven"}, "When?", draft.evidence)


@pytest.mark.parametrize("evidence,reply,accepted", [
    ("", "They never met.", False),
    ("They discussed cricket.", "They discussed cricket.", True),
    ("They discussed cricket.", "They met on Sunday.", False),
    ("They discussed cricket.", "They never met.", False),
    ("OtherContact met at 6 PM.", "Atharva met at 6 PM.", False),
    ("Notification: 2 messages", "They agreed to meet.", False),
])
def test_claim_requires_complete_matching_evidence(evidence, reply, accepted):
    result = replies.validate_reply(candidate(reply, evidence=evidence), "What happened?", evidence)
    assert (result is not None) is accepted


def test_missing_context_offers_only_a_clarification_for_review(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("Missing context must not invoke reply inference")
    monkeypatch.setattr(replies, "reply_chain", type("Chain", (), {"invoke": fail}))
    analysis = ClassifiedBatch(intent="QUESTION", category="Work", formality="FORMAL",
                               requires_reply=True, priority="MEDIUM")
    state = {"message": {"content": "What time?"}, "message_analysis": analysis,
             "conversation_context": "Preferences:\ncommunication_style: seven"}
    result = workflow.generate_reply_node(state)
    assert result["approval_status"] == "PENDING_APPROVAL"
    assert result["decision"] == "REVIEW_REQUIRED"
    assert result["reply_strategy"] == "CLARIFICATION"


def test_rejected_public_reply_creates_reviewable_clarification(monkeypatch):
    monkeypatch.setattr(replies, "generate_public_reply", lambda *args: None)
    result = workflow.generate_reply_node({
        "message": {"content": "What is this?"}, "context_requirement": "NOT_REQUIRED"})
    assert result["approval_status"] == "PENDING_APPROVAL"
    assert result["decision"] == "REVIEW_REQUIRED"
    assert result["generated_reply"]
    assert result["validation_rejection_reason"] == "PUBLIC_REPLY_REJECTED"


def test_only_confirmed_style():
    profile = dict(relationship_type="ACADEMIC", preferred_language="Hindi",
                   communication_style="Brief", imported_style="Automatically inferred")
    def render():
        return build_budgeted_context([], [], [], [], profile)[0]
    assert not render()
    profile["user_verified"] = True
    text = render()
    assert "ACADEMIC" in text and "Hindi" in text and "Brief" in text
    assert "Automatically inferred" not in text


def test_disjoint_examples():
    held = load("heldout")
    assert len(set(row["message"] for row in held)) >= 100
    development = {line.split(" =>")[0] for line in EXAMPLES.splitlines()}
    assert not development.intersection(row["message"] for row in held)

def test_review_state_is_durable(monkeypatch):
    from services import message_analysis_service as worker
    messages = [{"_id": 1, "conversation_id": "c", "message_type": "TEXT", "content": "When?",
                 "received_at": 1}]
    statuses = []
    monkeypatch.setattr(worker, "get_message", lambda key: messages[0])
    monkeypatch.setattr(worker, "run_batch", lambda *args: {"approval_status": "MANUAL_REVIEW"})
    monkeypatch.setattr(worker, "finish_batch", lambda key, status: statuses.append(status))
    monkeypatch.setattr(worker, "enqueue_memory_job", lambda *args: None)
    monkeypatch.setattr(worker, "record_batch_metrics", lambda *args: None)
    worker.process_batch({"batch_id": "b", "message_ids": [1]})
    assert statuses == ["MANUAL_REVIEW"]


def test_cross_conversation_profile_is_ignored(monkeypatch):
    from intelligence.retrieval import context_assembler as assembler
    monkeypatch.setattr(assembler, "get_profile", lambda cid: None)
    monkeypatch.setattr(assembler, "get_summary", lambda cid: None)
    monkeypatch.setattr(assembler, "get_memories", lambda *args, **kwargs: [])
    foreign = dict(user_verified=True, conversation_id="b", communication_style="private")
    context, profile, _ = assembler.assemble_context("a", [], [], fallback_profile=foreign)
    assert not profile and "private" not in context

def test_metadata_guard_preserves_scored_fields():
    model = ClassifiedBatch(intent="QUESTION", category="INFORMAL", formality="INFORMAL",
                            priority="HIGH", requires_reply=True)
    checked = model.checked_metadata("Have you seen the trailer?")
    assert checked.category == "UNKNOWN"
    assert checked.priority == "MEDIUM"
    assert checked.intent == model.intent and checked.requires_reply
    assert checked.formality == model.formality
    assert model.checked_metadata("Urgent, can you help?").priority == "HIGH"
    assert model.checked_metadata("Jaldi batao").priority == "HIGH"
