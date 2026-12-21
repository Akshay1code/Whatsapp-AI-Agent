import os
"""Combine bounded recent Mongo history with semantic history."""
from repositories.message_repository import get_history_before, search_keyword_messages
from intelligence.retrieval.query_rewrite import rewrite_query
from config.buffer_settings import ENABLE_QUERY_REWRITE
from services.semantic_search_service import semantic_search


def _id(value):
    return str(value) if value is not None else ""


def _before_current(item, current):
    timestamp = item.get("received_at")
    current_timestamp = current.get("received_at")
    if timestamp is None or current_timestamp is None:
        return False
    return (timestamp < current_timestamp or
            (timestamp == current_timestamp and
             _id(item.get("_id")) < _id(current.get("_id"))))


def retrieve_context(current_message, recent_limit=10, semantic_limit=5):
    conversation_id = current_message.get("conversation_id")
    if not conversation_id or not current_message.get("_id"):
        return [], []
    try:
        recent = get_history_before(
            conversation_id, current_message.get("received_at"), current_message["_id"],
            limit=recent_limit,
        )
    except Exception:
        recent = []
    try:
        semantic = semantic_search(
            current_message.get("content", ""), conversation_id, top_k=semantic_limit
        ) or []
    except Exception:
        semantic = []
    merged = {}
    for item in list(recent) + list(semantic):
        if (item.get("conversation_id") != conversation_id or
                _id(item.get("_id")) == _id(current_message.get("_id")) or
                not _before_current(item, current_message)):
            continue
        merged[_id(item.get("_id"))] = item
    ordered = sorted(merged.values(),
                     key=lambda item: (item.get("received_at"), _id(item.get("_id"))))
    return ordered, [_id(item.get("_id")) for item in ordered]


def retrieve_batch_context(batch_messages, semantic_limit=5):
    """Retrieve history once, excluding every message in the current batch."""
    if not batch_messages:
        return [], []
    latest = min(batch_messages, key=lambda item: (item.get("received_at"), _id(item.get("_id"))))
    conversation_id = latest.get("conversation_id")
    if not conversation_id or any(m.get("conversation_id") != conversation_id for m in batch_messages):
        raise ValueError("Invalid batch identity")
    excluded = {_id(item.get("_id")) for item in batch_messages}
    try:
        recent = get_history_before(conversation_id, latest.get("received_at"), latest["_id"], 10)
    except Exception:
        recent = []
    recent = [m for m in recent if m.get("conversation_id") == conversation_id and _before_current(m, latest)]
    original_query = " ".join(str(item.get("content") or "") for item in batch_messages)
    rewritten_query = rewrite_query(original_query, recent) if ENABLE_QUERY_REWRITE else original_query
    scores = {}
    documents = {}

    def add(rows, weight):
        for rank, item in enumerate(rows):
            key = _id(item.get("_id"))
            if not key or key in excluded or item.get("conversation_id") != conversation_id:
                continue
            if not _before_current(item, latest):
                continue
            scores[key] = scores.get(key, 0) + weight / (rank + 1)
            documents[key] = item

    add(reversed(recent), float(os.getenv("RECENCY_WEIGHT", "2.0")))
    for query in dict.fromkeys([original_query, rewritten_query]):
        add(semantic_search(query, conversation_id, semantic_limit) or [], 1)
    add(search_keyword_messages(conversation_id, rewritten_query, latest["received_at"],
                                [m["_id"] for m in batch_messages], 10), 0.8)
    for key, item in documents.items():
        if scores[key] >= 0.5 and str(item.get("content", "")).casefold().startswith(("correction:", "actually,", "update:")):
            scores[key] += 1.0
    threshold = float(os.getenv("HYBRID_MIN_SCORE", "0.15"))
    keys = [key for key in sorted(scores, key=scores.get, reverse=True)
            if scores[key] >= threshold][:semantic_limit]
    ranked = [dict(documents[key], rank_score=scores[key]) for key in keys]
    others = [m for m in recent if _id(m["_id"]) not in keys + list(excluded)]
    return ranked + others, keys + [_id(m["_id"]) for m in others]
