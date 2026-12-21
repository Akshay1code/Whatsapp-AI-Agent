from datetime import datetime

from bson import ObjectId

from config.database import messages_collection
from config.vector_database import collection
from intelligence.embeddings import embed_texts


def _timestamp(value):
    return value.isoformat() if isinstance(value, datetime) else str(value or "")


def upsert_message(message):
    """Index one Mongo document; Mongo remains the source of truth."""
    text = str(message.get("content") or "").strip()
    if not text:
        return False
    vector_id = str(message["_id"])
    collection.upsert(
        ids=[vector_id],
        embeddings=embed_texts([text]),
        documents=[text],
        metadatas=[{
            "conversation_id": str(message["conversation_id"]),
            "message_timestamp": _timestamp(message.get("received_at")),
        }],
    )
    return True


def search_vectors(query, conversation_id, top_k=5):
    if not query or not conversation_id or collection.count() == 0:
        return []
    result = collection.query(
        query_embeddings=embed_texts([query]),
        n_results=max(1, int(top_k)),
        where={"conversation_id": str(conversation_id)},
        include=["distances", "metadatas"],
    )
    ids = result.get("ids", [[]])[0]
    distances = result.get("distances", [[]])[0]
    return [{"message_id": message_id, "distance": distance}
            for message_id, distance in zip(ids, distances)]


def get_source_messages(results):
    """Resolve vector IDs back to Mongo, dropping stale/deleted records."""
    documents = []
    for result in results:
        try:
            document = messages_collection.find_one({"_id": ObjectId(result["message_id"])})
        except Exception:
            document = None
        if document:
            document["distance"] = result["distance"]
            documents.append(document)
    return documents
