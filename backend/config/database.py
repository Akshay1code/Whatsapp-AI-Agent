import os

from dotenv import load_dotenv
from pymongo import MongoClient


load_dotenv()

MONGODB_URI = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
MONGODB_DATABASE = os.getenv("MONGODB_DATABASE", "whatsapp_agent")

# MongoClient manages a connection pool and is intended to be reused.
mongo_client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
database = mongo_client[MONGODB_DATABASE]
conversations_collection = database["conversations"]
messages_collection = database["messages"]
message_analysis_collection = database["message_analysis"]
analysis_jobs_collection = database["analysis_jobs"]
vector_jobs_collection = database["vector_jobs"]
conversation_buffers_collection = database["conversation_buffers"]
analysis_batches_collection = database["analysis_batches"]
conversation_summaries_collection = database["conversation_summaries"]
reply_drafts_collection = database["reply_drafts"]
contact_profiles_collection = database["contact_profiles"]
agent_memories_collection = database["agent_memories"]
memory_jobs_collection = database["memory_jobs"]
assistant_sessions_collection = database["assistant_sessions"]
tasks_collection = database["tasks"]
owner_profiles_collection = database["owner_profiles"]
attention_items_collection = database["attention_items"]
language_normalizations_collection = database["language_normalizations"]
notification_dedup_collection = database["notification_dedup"]


def create_indexes():
    """Create indexes required by the conversation and message queries."""
    conversations_collection.create_index(
        [("conversation_type", 1), ("conversation_name", 1)],
        unique=True,
        name="unique_conversation_identity",
    )
    notification_dedup_collection.create_index("dedup_key", unique=True, name="unique_notification_dedup_key")
    notification_dedup_collection.create_index("expires_at", expireAfterSeconds=0)
    notification_dedup_collection.create_index(
        "accepted_at", partialFilterExpression={"pending_capture": {"$exists": True}})
    messages_collection.create_index(
        [("conversation_id", 1), ("received_at", -1)],
        name="conversation_messages_by_time",
    )
    messages_collection.create_index("import_fingerprint", unique=True, sparse=True)
    messages_collection.create_index("capture_id", unique=True,
                                     partialFilterExpression={"capture_id": {"$type": "string"}})
    message_analysis_collection.create_index("incoming_ids")
    messages_collection.create_index([("record_kind", 1), ("_id", -1)])
    messages_collection.create_index("pending_buffer", sparse=True)
    analysis_batches_collection.create_index("message_ids")
    analysis_batches_collection.create_index(
        "message_ids", unique=True, name="unique_inbox_batch_message",
        partialFilterExpression={"inbox_batch": True})
    messages_collection.create_index("event_id", unique=True, sparse=True)
    messages_collection.create_index("notification_snapshot", unique=True, sparse=True)
    message_analysis_collection.create_index("message_id", unique=True)
    analysis_jobs_collection.create_index(
        [("status", 1), ("created_at", 1)], name="analysis_jobs_pending"
    )
    # enqueue_analysis is intentionally an upsert keyed by message_id.  Keep
    # the key unique so concurrent webhook/worker recovery cannot create two
    # analysis jobs for one persisted message.
    analysis_jobs_collection.create_index("message_id", unique=True,
                                          name="unique_analysis_job_message")
    vector_jobs_collection.create_index("message_id", unique=True)
    vector_jobs_collection.create_index([("status", 1), ("created_at", 1)])
    reply_drafts_collection.create_index("message_id", unique=True)
    reply_drafts_collection.create_index("batch_id", unique=True, sparse=True)
    reply_drafts_collection.create_index([("approval_status", 1), ("updated_at", -1)])
    contact_profiles_collection.create_index("conversation_id", unique=True)
    database.group_memberships.create_index([("group_id", 1), ("contact_id", 1)], unique=True)
    database.group_memberships.create_index("contact_id")
    agent_memories_collection.create_index([("conversation_id", 1), ("updated_at", -1)])
    memory_jobs_collection.create_index("message_id", unique=True)
    memory_jobs_collection.create_index([("status", 1), ("created_at", 1)])
    conversation_buffers_collection.create_index(
        [("conversation_id", 1), ("notification_key", 1)], unique=True,
        partialFilterExpression={"status": "ACTIVE"}, name="active_notification_window")
    if "conversation_id_1" in conversation_buffers_collection.index_information():
        conversation_buffers_collection.drop_index("conversation_id_1")
    conversation_buffers_collection.create_index([("status", 1), ("process_after", 1)])
    analysis_batches_collection.create_index("batch_id", unique=True)
    analysis_batches_collection.create_index([("status", 1), ("created_at", 1)])
    conversation_summaries_collection.create_index("conversation_id", unique=True)
    assistant_sessions_collection.create_index("session_id", unique=True)
    database.alerts.create_index("key", unique=True)
    database.alerts.create_index("created_at")
    tasks_collection.create_index("origin", unique=True, sparse=True)
    tasks_collection.create_index([("status", 1), ("remind_at", 1)])
    reply_drafts_collection.create_index("dispatch_id", unique=True, sparse=True)
    reply_drafts_collection.create_index([("delivery_status", 1), ("expires_at", 1)])
    reply_drafts_collection.create_index("claimed_at")
    messages_collection.create_index([("conversation_id", 1), ("received_at", -1), ("_id", -1)])
    tasks_collection.create_index([("status", 1), ("conversation_id", 1)])
    owner_profiles_collection.create_index("owner_id", unique=True)
    attention_items_collection.create_index([("status", 1), ("severity", -1), ("updated_at", -1)])
    attention_items_collection.create_index([("conversation_id", 1), ("matter_key", 1), ("status", 1)])
    attention_items_collection.create_index("source_message_ids")
    language_normalizations_collection.create_index("cache_key", unique=True)
    attention_items_collection.create_index([("conversation_id", 1), ("active_key", 1)],
                                              unique=True, partialFilterExpression={"active_key": {"$exists": True}},
                                              name="one_active_matter")


def check_database_connection():
    """Raise a PyMongo exception if MongoDB cannot be reached."""
    mongo_client.admin.command("ping")
