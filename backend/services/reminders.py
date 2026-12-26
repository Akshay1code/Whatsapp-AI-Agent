"""Persistent, local-only reminders. No push transport."""
import re
from bson import ObjectId
from config.database import database as db
from services.automation import now, sweep


def alert(key, title, cid=None, sources=None):
    low = title.casefold()
    if key.startswith("login:") or any(x in low for x in ("security", "phishing", "otp", "credential")):
        category, severity = "SECURITY", "HIGH"
    elif "unverified identity" in low:
        category, severity = "IDENTITY_VERIFICATION", "MEDIUM"
    elif "no supported recipient-facing answer" in low:
        category, severity = "AI_LIMITATION", "INFO"
    elif any(x in low for x in ("failed", "unavailable", "queue")):
        category, severity = "OPERATIONAL", "MEDIUM"
    else:
        category, severity = "POLICY", "INFO"
    stamp = now()
    db.alerts.update_one({"key": key}, {"$set": {"last_seen_at": stamp, "category": category, "severity": severity},
                         "$setOnInsert": {"title": title, "conversation_id": cid, "source_message_ids": sources or [],
                                          "read": False, "status": "OPEN", "created_at": stamp},
                         "$inc": {"occurrences": 1}}, upsert=True)


def infer(cid, title, sources, kind, origin):
    db.tasks.update_one({"origin": origin}, {"$setOnInsert": {
        "conversation_id": cid, "title": title, "source_message_ids": sources,
        "kind": kind, "confirmed": False, "status": "PENDING", "created_at": now()}}, upsert=True)


def from_memory(memory):
    if not memory or memory["memory_type"] not in ("COMMITMENT", "EVENT"):
        return
    cid = memory["conversation_id"]
    keys = [ObjectId(v) for v in memory.get("source_message_ids", []) if ObjectId.is_valid(v)]
    for item in db.messages.find({"conversation_id": cid, "_id": {"$in": keys}}):
        # Retain the actual sentence rather than inventing a due date from model output.
        text = item.get("content") or ""
        if re.search(r"(?i)\b(submit|assignment|thesis|homework|submission)\b", text):
            kind = "ACADEMIC"
        elif re.search(r"(?i)\b(deadline|due|before|by tomorrow)\b", text):
            kind = "DEADLINE"
        elif re.search(r"(?i)\b(i will|i'll|promise|karunga|karungi|commit)\b", text):
            kind = "COMMITMENT"
        else:
            continue
        infer(cid, text, [str(item["_id"])], kind, "source:" + str(item["_id"]))


def tick():
    sweep()
    for task in db.tasks.find({"confirmed": True, "status": "PENDING",
                               "remind_at": {"$lte": now()}, "notified": False}).limit(100):
        alert("task:" + str(task["_id"]) + ":" + str(task["remind_at"]), task["title"],
              task.get("conversation_id"), task.get("source_message_ids"))
        db.tasks.update_one({"_id": task["_id"], "remind_at": task["remind_at"]},
                            {"$set": {"notified": True}})
