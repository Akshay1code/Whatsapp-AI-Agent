from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parents[1] / "backend"))

from intelligence.decision_engine import evaluate_policy
import intelligence.workflow as workflow_module
from intelligence.workflow import check_eligibility, build_workflow
from intelligence.schemas import MessageAnalysis


def analysis(category="Casual", requires_reply=True):
    return SimpleNamespace(category=category, requires_reply=requires_reply)


def message(**overrides):
    value = {"message_type": "TEXT", "content": "Can you reply?",
             "sender_name": "Friend", "conversation_type": "PERSONAL"}
    value.update(overrides)
    return value


def test_policy_branches(monkeypatch):
    assert evaluate_policy(message(message_type="STICKER"), analysis())[0] == "IGNORE"
    assert evaluate_policy(message(content="OTP 123456"), analysis())[0] == "IGNORE"
    assert evaluate_policy(message(conversation_type="GROUP"), analysis())[0] == "REVIEW_REQUIRED"
    assert evaluate_policy(message(sender_name="Unknown"), analysis())[0] == "REVIEW_REQUIRED"
    assert evaluate_policy(message(), analysis("Academic"))[0] == "REVIEW_REQUIRED"
    assert evaluate_policy(message(), analysis(requires_reply=False))[0] == "NO_REPLY_REQUIRED"
    assert evaluate_policy(message(contact_profile={"user_verified": True,
                                                   "auto_reply_allowed": True}), analysis())[0] == "DRAFT_REPLY"


def test_non_text_never_reaches_llm():
    result = check_eligibility({"message": message(message_type="PHOTO", content="caption")})
    assert result["decision"] == "IGNORE"


def test_workflow_compiles():
    assert build_workflow() is not None


def test_full_draft_workflow_with_mocked_llm_and_storage(monkeypatch):
    fake_analysis = MessageAnalysis(intent="answer", category="Casual",
                                    formality="INFORMAL", priority="LOW",
                                    requires_reply=True)
    monkeypatch.setattr(workflow_module, "retrieve_context", lambda message: ([], []))
    from intelligence import reply_generation as replies
    monkeypatch.setattr(replies, "reason_batch", lambda *args: replies.ConversationPlan(
        intent="QUESTION", category="Casual", formality="INFORMAL", priority="LOW",
        requires_reply=True, needs_history=True, reply=""))
    monkeypatch.setattr(workflow_module, "generate_reply", lambda context, message, analysis: "Sure, sounds good!")
    monkeypatch.setattr(workflow_module, "save_draft", lambda *args, **kwargs: None)
    monkeypatch.setattr(workflow_module, "save_analysis", lambda *args, **kwargs: None)

    result = workflow_module.workflow.invoke({
        "message_id": "m1", "conversation_id": "c1",
        "message": {**message(), "conversation_id": "c1",
                     "contact_profile": {"user_verified": True,
                                         "auto_reply_allowed": True}}, "errors": [],
    })

    assert result["decision"] == "DRAFT_REPLY"
    assert result["approval_status"] == "PENDING_APPROVAL"
    assert result["generated_reply"] == "Sure, sounds good!"
