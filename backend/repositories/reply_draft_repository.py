from datetime import datetime, timezone

from config.database import reply_drafts_collection
from pymongo import ReturnDocument
from uuid import uuid4


def correction(draft, after, at):
    return {"id": str(uuid4()), "before": draft["generated_reply"], "after": after, "at": at}


def save_draft(message_id, conversation_id, generated_reply, decision_reason,
               status="PENDING_APPROVAL", batch_id=None, metadata=None):
    now = datetime.now(timezone.utc)
    identity = {"batch_id": batch_id} if batch_id else {"message_id": message_id}
    reply_drafts_collection.update_one(
        identity,
        {"$setOnInsert": {**(metadata or {}), "version": 1, "record_kind": "generated_draft",
                           "provenance_history": [{"kind": "generated_draft", "at": now}],
                           "message_id": message_id, "conversation_id": conversation_id,
                           "generated_reply": generated_reply,
                           "approval_status": status, "decision_reason": decision_reason,
                           **({"batch_id": batch_id} if batch_id else {}),
                           "created_at": now, "updated_at": now}},
        upsert=True,
    )
    return reply_drafts_collection.find_one(identity)


VALID_TRANSITIONS = {
    "PENDING_APPROVAL": {"APPROVED", "REJECTED", "EXPIRED"},
}


def update_draft(draft_id, status, generated_reply=None):
    if status == "APPROVED" or generated_reply is not None:
        return None
    update = {"approval_status": status, "updated_at": datetime.now(timezone.utc)}
    if generated_reply is not None:
        update["generated_reply"] = generated_reply
    draft = reply_drafts_collection.find_one({"_id": draft_id})
    if not draft or status not in VALID_TRANSITIONS.get(draft.get("approval_status"), set()):
        return None
    events = {"provenance_history": {"kind": "draft_" + status.casefold(), "at": update["updated_at"]}}
    if status == "REJECTED" and draft.get("generated_reply"):
        events["feedback"] = correction(draft, None, update["updated_at"])
    return reply_drafts_collection.find_one_and_update(
        {"_id": draft_id, "approval_status": "PENDING_APPROVAL", "version": draft.get("version")},
        {"$set": update, "$push": events},
        return_document=ReturnDocument.AFTER
    )


def expire_drafts(before):
    return reply_drafts_collection.update_many(
        {"approval_status": "PENDING_APPROVAL", "updated_at": {"$lt": before}},
        {"$set": {"approval_status": "EXPIRED", "updated_at": datetime.now(timezone.utc)}}
    ).modified_count
