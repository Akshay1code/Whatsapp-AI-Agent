from pathlib import Path
from types import SimpleNamespace

import pytest

from intelligence.retrieval.context_builder import redact
from intelligence.reply_generation import ReplyDraft, validate_reply, generate_reply
from services.vector_index_service import eligible_message


@pytest.mark.parametrize("text", ["Room 2025 at 1530", "the secret is out", "Room 123456", "in 2027"])
def test_normal_facts(text):
    assert redact(text) == text
    assert eligible_message({"content": text, "message_type": "TEXT"})


@pytest.mark.parametrize("text", ["OTP is 123456", "123456 is your OTP", "PIN: 5432", "password is hunter2",
                                  "secret=abc123", "fake@example.org", "+91 98765 43210"])
def test_private_facts(text):
    assert "[REDACTED]" in redact(text)
    assert not eligible_message({"content": text, "message_type": "TEXT"})


def test_first_person():
    evidence = "My class starts at 1530."
    draft = ReplyDraft(reply="My class begins at 1530.", evidence=evidence, needs_review=False)
    assert validate_reply(draft, "When?", evidence)
    for unsafe in ("I agree", "I can pay", "We will meet at 1530", "I am available at 1530"):
        assert not validate_reply(draft.model_copy(update={"reply": unsafe}), "When?", evidence)


def test_safe_request():
    assert generate_reply("", "Send the payment", SimpleNamespace(intent="REQUEST")) == "Could you give me a little more context?"


def test_vector_path():
    from config.vector_database import resolve_vector_path
    assert resolve_vector_path("./data/chroma") == Path(__file__).resolve().parents[1] / "backend/data/chroma"


def test_normal_facts_reach_policy():
    from intelligence.decision_engine import is_sensitive
    from api import clean
    assert not is_sensitive("Class at 1530 in 2027")
    assert clean("the secret is out") == "the secret is out"
    assert is_sensitive("My OTP is 1530")


@pytest.mark.parametrize("text", ["password: abc", "secret=xyz", "token: out123", "OTP code is 234567", "PIN number 4567"])
def test_contextual_secrets(text):
    assert text.split()[-1] not in redact(text)
    assert not eligible_message({"message_type": "TEXT", "content": text})
