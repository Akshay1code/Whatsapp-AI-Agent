import os
import uuid
from intelligence.assistant_routing import final_answer, route_query

from intelligence.assistant_workflow import assistant_workflow
from repositories.assistant_repository import (append_session_messages,
                                                create_or_get_session)
from services.inference_control import INFERENCE_LOCK

def chat(message, session_id=None, conversation_id=None):
    query = str(message or "").strip()
    if os.getenv("ENABLE_COMPANION_ROUTER", "false").lower() == "true":
        intent, direct = route_query(query)
        if direct is not None:
            session_id = session_id or str(uuid.uuid4())
            create_or_get_session(session_id)
            append_session_messages(session_id, query, direct)
            return {"answer": direct, "session_id": session_id, "tools_used": [], "source_message_ids": [], "intent": intent}
    session_id = session_id or str(uuid.uuid4())
    create_or_get_session(session_id)
    with INFERENCE_LOCK:
        result = assistant_workflow.invoke({"query": query, "conversation_id": conversation_id})
    answer = final_answer(result.get("answer", "I could not answer that from the available data."))
    append_session_messages(session_id, message, answer)
    return {"answer": answer, "session_id": session_id,
            "tools_used": result.get("tools_used", []),
            "source_message_ids": result.get("source_message_ids", [])}
