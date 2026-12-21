from datetime import datetime, timezone
from intelligence.assistant_routing import final_answer

from config.database import assistant_sessions_collection


def get_session(session_id):
    session = assistant_sessions_collection.find_one({"session_id": session_id})
    if session:
        for message in session.get("messages", []):
            if message.get("role") == "assistant":
                message["content"] = final_answer(message.get("content", ""))
    return session


def create_or_get_session(session_id):
    now = datetime.now(timezone.utc)
    assistant_sessions_collection.update_one(
        {"session_id": session_id},
        {"$setOnInsert": {"session_id": session_id, "messages": [], "created_at": now},
         "$set": {"updated_at": now}}, upsert=True,
    )
    return get_session(session_id)


def append_session_messages(session_id, user_message, assistant_message):
    assistant_message = final_answer(assistant_message)
    assistant_sessions_collection.update_one(
        {"session_id": session_id},
        {"$push": {"messages": {"$each": [
            {"role": "user", "content": user_message},
            {"role": "assistant", "content": assistant_message},
        ], "$slice": -12}}, "$set": {"updated_at": datetime.now(timezone.utc)}},
    )


def list_sessions(limit=50):
    return list(assistant_sessions_collection.find({}, {"messages": 0})
                .sort("updated_at", -1).limit(max(1, min(int(limit), 100))))


def delete_session(session_id):
    return assistant_sessions_collection.delete_one({"session_id": session_id}).deleted_count == 1
