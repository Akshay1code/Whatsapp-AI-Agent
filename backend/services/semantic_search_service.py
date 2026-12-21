from repositories.vector_repository import get_source_messages, search_vectors
from config.buffer_settings import VECTOR_DISTANCE_THRESHOLD


def semantic_search(query, conversation_id, top_k=5):
    """Return original Mongo messages ranked by Chroma cosine distance."""
    try:
        return [item for item in get_source_messages(search_vectors(query, conversation_id, top_k))
                if item.get("distance", 0) <= VECTOR_DISTANCE_THRESHOLD]
    except Exception:
        # Search should not take down the webhook or caller when the index is unavailable.
        return []
