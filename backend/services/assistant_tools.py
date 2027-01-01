"""Allowlisted, conversation-scoped assistant tools."""
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Optional

from bson import ObjectId
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from config.database import agent_memories_collection, message_analysis_collection, messages_collection
from repositories.contact_profile_repository import get_profile
from repositories.conversation_repository import list_conversations
from repositories.memory_repository import get_memories
from repositories.message_repository import get_latest_messages
from repositories.reply_draft_repository import save_draft
from repositories.task_repository import get_pending_tasks
from services.semantic_search_service import semantic_search


def _object_id(value):
    if not ObjectId.is_valid(value):
        raise ValueError("conversation_id must be a valid MongoDB ObjectId")
    return ObjectId(value)


def _clean(value):
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, dict):
        return {key: _clean(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_clean(item) for item in value]
    return value


class ConversationArgs(BaseModel):
    conversation_id: str = Field(description="MongoDB conversation ObjectId")


class SearchArgs(ConversationArgs):
    query: str = Field(min_length=1, max_length=500)
    top_k: int = Field(default=5, ge=1, le=10)


class LimitArgs(BaseModel):
    limit: int = Field(default=20, ge=1, le=100)


class DraftArgs(ConversationArgs):
    instruction: str = Field(min_length=1, max_length=500)
    confirmed: bool = Field(default=False, description="Explicit user confirmation to create a draft")


class RecentArgs(ConversationArgs):
    limit: int = Field(default=20, ge=1, le=100)


class MemoryArgs(ConversationArgs):
    limit: int = Field(default=20, ge=1, le=50)


class OptionalConversationArgs(BaseModel):
    conversation_id: Optional[str] = None


class CountArgs(OptionalConversationArgs):
    today: bool = False


class PendingArgs(OptionalConversationArgs):
    limit: int = Field(default=50, ge=1, le=50)


class ImportantArgs(ConversationArgs):
    limit: int = Field(default=20, ge=1, le=100)


def _list_conversations(limit=100):
    return [_clean(item) for item in list_conversations(limit)]


def message_record(item):
    mid = str(item["_id"])
    return {"message_id": mid, "source_message_ids": [mid],
            "sender": "Me" if item.get("direction") == "outgoing" else item.get("sender_name") or "Unknown",
            "content": item.get("content") or "", "received_at": str(item.get("received_at") or "")}


def _recent_chats(limit=20):
    rows = messages_collection.find().sort("received_at", -1).limit(limit)
    return [message_record(row) for row in rows]


def _get_recent_messages(conversation_id, limit=20):
    return [message_record(item) for item in get_latest_messages(_object_id(conversation_id), limit)]


def _search_conversation(conversation_id, query, top_k=5):
    cid = _object_id(conversation_id)
    return [message_record(item) for item in semantic_search(query, cid, top_k)
            if item.get("conversation_id") == cid]


def _get_contact_profile(conversation_id):
    return _clean(get_profile(_object_id(conversation_id)) or {})


def _get_contact_memories(conversation_id, limit=20):
    return [_clean(item) for item in get_memories(_object_id(conversation_id), limit)]


def _summarize_conversation(conversation_id):
    memories = _get_contact_memories(conversation_id, 50)
    summaries = [item for item in memories if item.get("memory_type") == "CONVERSATION_SUMMARY"]
    return summaries[:5]


def _count_messages(conversation_id=None, today=False):
    query = {}
    if conversation_id:
        query["conversation_id"] = _object_id(conversation_id)
    if today:
        now = datetime.now(ZoneInfo("Asia/Kolkata"))
        query["received_at"] = {"$gte": now.replace(hour=0, minute=0, second=0, microsecond=0)}
    return messages_collection.count_documents(query)


def _get_pending_commitments(conversation_id=None):
    if conversation_id:
        values = get_memories(_object_id(conversation_id), 50)
    else:
        values = list(agent_memories_collection.find({"memory_type": "COMMITMENT"}).limit(100))
    memories = [_clean(item) for item in values if item.get("memory_type") == "COMMITMENT"]
    tasks = [_clean(item) for item in get_pending_tasks(_object_id(conversation_id) if conversation_id else None)]
    return {"commitment_memories": memories, "tasks": tasks}


def _get_important_messages(conversation_id, limit=20):
    cid = _object_id(conversation_id)
    ids = message_analysis_collection.distinct("message_id", {
        "conversation_id": cid, "analysis.priority": {"$in": ["HIGH", "URGENT"]}})
    rows = messages_collection.find({"conversation_id": cid, "_id": {"$in": ids}})
    return [message_record(row) for row in rows.sort("received_at", -1).limit(limit)]


def _get_pending_reply_drafts(limit=50, conversation_id=None):
    from config.database import reply_drafts_collection
    query = {"approval_status": "PENDING_APPROVAL"}
    if conversation_id:
        query["conversation_id"] = _object_id(conversation_id)
    return [{"message_id": str(row["message_id"])} for row in reply_drafts_collection.find(
        query, {"message_id": 1}).sort("updated_at", -1).limit(limit)]


def _generate_reply_draft(conversation_id, instruction, confirmed=False):
    if not confirmed:
        return {"status": "confirmation_required",
                "message": "Set confirmed=true to create a pending draft"}
    conversation = _object_id(conversation_id)
    messages = get_latest_messages(conversation, 10)
    if not messages:
        return {"status": "error", "message": "No source message exists for this conversation"}
    latest = messages[0]
    analysis = message_analysis_collection.find_one({"message_id": latest["_id"]})
    if not analysis:
        return {"status": "error", "message": "The latest message has not been analyzed yet"}
    from intelligence.reply_generation import generate_reply
    from intelligence.schemas import MessageAnalysis
    from intelligence.retrieval.context_builder import build_context
    reply = generate_reply(build_context(list(reversed(messages[1:]))), f"{latest.get('content')}\nUser instruction: {instruction}",
                           MessageAnalysis.model_validate(analysis["analysis"]))
    if not reply:
        return {"status": "MANUAL_REVIEW"}
    draft = save_draft(latest["_id"], conversation, reply, "Created by authenticated assistant request")
    return {"status": "PENDING_APPROVAL", "draft_id": _clean(draft.get("_id")) if draft else None,
            "generated_reply": reply}


TOOLS = [
    StructuredTool.from_function(_count_messages, name="count_messages",
                                 description="Count stored messages.", args_schema=CountArgs),
    StructuredTool.from_function(_recent_chats, name="recent_chats",
                                 description="Recent messages across chats.", args_schema=LimitArgs),
    StructuredTool.from_function(_list_conversations, name="list_conversations",
                                 description="List known WhatsApp conversations.", args_schema=LimitArgs),
    StructuredTool.from_function(_get_recent_messages, name="get_recent_messages",
                                 description="Get recent messages for one conversation.", args_schema=RecentArgs),
    StructuredTool.from_function(_search_conversation, name="search_conversation",
                                 description="Search semantic history within exactly one conversation.", args_schema=SearchArgs),
    StructuredTool.from_function(_get_contact_profile, name="get_contact_profile",
                                 description="Get one conversation's contact profile.", args_schema=ConversationArgs),
    StructuredTool.from_function(_get_contact_memories, name="get_contact_memories",
                                 description="Get persistent memories for one conversation.", args_schema=MemoryArgs),
    StructuredTool.from_function(_summarize_conversation, name="summarize_conversation",
                                 description="Get stored conversation summaries.", args_schema=ConversationArgs),
    StructuredTool.from_function(_get_pending_commitments, name="get_pending_commitments",
                                 description="Get commitment memories for a conversation.", args_schema=OptionalConversationArgs),
    StructuredTool.from_function(_get_important_messages, name="get_important_messages",
                                 description="Get high-priority messages for one conversation.", args_schema=ImportantArgs),
    StructuredTool.from_function(_get_pending_reply_drafts, name="get_pending_reply_drafts",
                                 description="List reply drafts waiting for human approval.", args_schema=PendingArgs),
    StructuredTool.from_function(_generate_reply_draft, name="generate_reply_draft",
                                 description="Generate a pending reply draft; never sends it.", args_schema=DraftArgs),
]
TOOL_MAP = {tool.name: tool for tool in TOOLS if tool.name != "generate_reply_draft"}
