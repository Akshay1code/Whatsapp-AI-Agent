from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "backend"))

from intelligence.communication_style import analyze_outgoing_style
from intelligence.retrieval import context_assembler


def test_style_uses_only_verified_outgoing_messages():
    result = analyze_outgoing_style([
        {"direction": "incoming", "content": "please use English"},
        {"direction": "outgoing", "content": "kal milte hain", "source": "whatsapp_export"},
        {"direction": "outgoing", "content": "secret incoming", "source": "webhook"},
    ])
    assert result["preferred_language"] == "Hindi"
    assert result["typical_message_length"] == len("kal milte hain")


def test_context_assembler_keeps_memory_conversation_local(monkeypatch):
    monkeypatch.setattr(context_assembler, "get_profile",
                        lambda conversation_id: {"conversation_id": conversation_id,
                                                 "preferred_language": "Hindi"})
    monkeypatch.setattr(context_assembler, "get_memories",
                        lambda conversation_id, limit: [{"conversation_id": conversation_id,
                                                        "memory_type": "PREFERENCE",
                                                        "content": "Use Hindi"}])
    result, profile, memories = context_assembler.assemble_context("c1", [], [])
    assert "Use Hindi" in result
    assert profile["conversation_id"] == "c1"
    assert memories[0]["conversation_id"] == "c1"
