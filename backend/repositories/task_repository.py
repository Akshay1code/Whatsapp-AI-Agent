from datetime import datetime, timezone

from config.database import tasks_collection

TASK_STATUSES = {"PENDING", "COMPLETED", "CANCELLED"}


def create_task(conversation_id, title, due_date=None, source_message_ids=None):
    document = {"conversation_id": conversation_id, "title": str(title).strip(),
                "due_date": due_date, "status": "PENDING",
                "source_message_ids": source_message_ids or [],
                "created_at": datetime.now(timezone.utc)}
    return tasks_collection.insert_one(document).inserted_id


def get_pending_tasks(conversation_id=None):
    query = {"status": "PENDING"}
    if conversation_id is not None:
        query["conversation_id"] = conversation_id
    return list(tasks_collection.find(query).sort("created_at", -1).limit(100))
