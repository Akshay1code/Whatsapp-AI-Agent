from datetime import datetime, timezone

from config.database import agent_memories_collection
from pymongo import ReturnDocument

MEMORY_TYPES = {"FACT", "PREFERENCE", "EVENT", "COMMITMENT", "CONVERSATION_SUMMARY"}


def get_memories(conversation_id, limit=20):
    return list(agent_memories_collection.find({"conversation_id": conversation_id})
                .sort("updated_at", -1).limit(max(1, min(int(limit), 50))))


def upsert_memory(conversation_id, memory):
    memory_type = memory.get("memory_type")
    content = str(memory.get("content") or "").strip()
    if memory_type not in MEMORY_TYPES or not content:
        return None
    now = datetime.now(timezone.utc)
    query = {"conversation_id": conversation_id, "memory_type": memory_type,
             "content": content}
    update = {
        "$addToSet": {"source_message_ids": {"$each": memory.get("source_message_ids", [])}},
        "$setOnInsert": {"created_at": now, "updated_at": now,
                         "confidence": float(memory.get("confidence", 0)),
                         "verification_status": "INFERRED"},
    }
    agent_memories_collection.update_one(query, update, upsert=True)
    return agent_memories_collection.find_one(query)


def update_memory(memory_id, values):
    values = dict(values)
    values["updated_at"] = datetime.now(timezone.utc)
    return agent_memories_collection.find_one_and_update(
        {"_id": memory_id}, {"$set": values}, return_document=ReturnDocument.AFTER
    )


def delete_memory(memory_id):
    return agent_memories_collection.delete_one({"_id": memory_id}).deleted_count == 1
