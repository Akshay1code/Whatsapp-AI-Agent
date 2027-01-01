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


def append_session_messages(session_id, user_message, assistant_message, *, last_contact=None):
    changes = {"updated_at": datetime.now(timezone.utc)}
    if last_contact is not None:
        changes["last_contact"] = last_contact
    scope = {"contact": last_contact} if last_contact is not None else {}
    assistant_message = final_answer(assistant_message)
    assistant_sessions_collection.update_one(
        {"session_id": session_id},
        {"$push": {"messages": {"$each": [
            {"role": "user", "content": user_message, **scope},
            {"role": "assistant", "content": assistant_message, **scope},
        ], "$slice": -12}}, "$set": changes},
    )


def list_sessions(limit=50):
    return list(assistant_sessions_collection.find({}, {"messages": 0})
                .sort("updated_at", -1).limit(max(1, min(int(limit), 100))))


def delete_session(session_id):
    return assistant_sessions_collection.delete_one({"session_id": session_id}).deleted_count == 1
