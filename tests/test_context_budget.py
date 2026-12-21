from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "backend"))

from intelligence.retrieval.context_builder import build_budgeted_context, estimate_tokens
from intelligence.retrieval.query_rewrite import rewrite_query


def test_context_budget_is_enforced():
    messages = [{"received_at": "2026", "sender_name": "A", "message_type": "TEXT",
                 "content": "long context " * 100} for _ in range(30)]
    context, metrics = build_budgeted_context(messages[:2], messages, messages, [], {}, token_budget=300)
    assert metrics["context_tokens"] <= 300


def test_short_hinglish_follow_up_is_expanded_without_changing_original():
    original = "Kitne baje?"
    rewritten = rewrite_query(original, [{"content": "Cricket ground book kar liya hai."}])
    assert original in rewritten
    assert "Cricket ground" in rewritten
