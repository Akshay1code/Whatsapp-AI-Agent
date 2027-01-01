"""Durable snapshot comparison and idempotent handoff to the message inbox."""
import hashlib
import json
from uuid import uuid4

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from config.database import database as db
from repositories.message_repository import insert_message


def decode_entries(raw, framing):
    if framing != "json-v1":
        return None
    try:
        entries = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(entries, list) or not 1 <= len(entries) <= 50:
        return None
    seen_ids = set()
    for entry in entries:
        if not isinstance(entry, dict) or entry.keys() - {"text", "event_id"}:
            return None
        body = entry.get("text")
        if not isinstance(body, str) or not body.strip() or len(body) > 16000 or "\x00" in body:
            return None
        if "event_id" in entry:
            event = entry["event_id"]
            if (not isinstance(event, str) or not 1 <= len(event) <= 128 or not event.isascii()
                    or not all(ch.isalnum() or ch in "_-" for ch in event) or event in seen_ids):
                return None
            seen_ids.add(event)
    return entries


def materialize(state):
    """Replay the staged writes after an interruption without rearming the inbox."""
    receipts = []
    inserted = []
    conflict = False
    for item in state["pending"]:
        event = item.get("snapshot_event_id")
        try:
            mid = insert_message(state["conversation_id"], item, event_id=event)
        except ValueError:
            # A genuine source ID that clashes with another capture is unsafe.
            # Keep the observation for review and do not reuse the conflicting ID.
            conflict = True
            mid = insert_message(state["conversation_id"], dict(item, auto_capture_eligible=False))
        row = db.messages.find_one({"_id": mid}, {"capture_id": 1, "snapshot_staged": 1})
        if mid == item["message_object_id"]:
            inserted.append(mid)
        receipts.append({"message_id": mid, "capture_id": row["capture_id"]})
    if conflict:
        db.messages.update_many({"_id": {"$in": inserted}}, {"$set": {"auto_capture_eligible": False}})
    db.messages.update_many({"_id": {"$in": inserted}, "snapshot_staged": True},
                            {"$set": {"pending_buffer": True}, "$unset": {"snapshot_staged": ""}})
    db.notification_snapshots.update_one(
        {"_id": state["_id"], "version": state["version"], "pending": {"$exists": True}},
        {"$set": {"receipts": receipts}, "$unset": {"pending": ""}})
    return receipts


def recover_pending_snapshots():
    for state in db.notification_snapshots.find({"pending": {"$exists": True}}).limit(25):
        materialize(state)


def track_snapshot(conversation_id, slot, raw, framing, parsed, source_event, parse_entry, check_capacity):
    # The digest only indexes the conversation/slot tuple. Snapshot equality
    # and message event identity are evaluated independently.
    key = hashlib.sha256(json.dumps([str(conversation_id), *slot]).encode()).hexdigest()
    entries = decode_entries(raw, framing)
    can_append = bool(entries and entries[-1]["text"] == parsed["notification_text"]
                      and (not source_event or source_event == entries[-1].get("event_id")))
    current = entries if can_append else raw
    for _ in range(12):
        prior = db.notification_snapshots.find_one({"_id": key})
        if prior and "pending" in prior:
            materialize(prior)
            continue
        history = ([{"snapshot": prior["snapshot"], "receipts": prior["receipts"],
                     "source_event": prior.get("source_event")}]
                   + prior.get("recent", [])) if prior else []
        for known in history:
            if (current == known["snapshot"] and (isinstance(current, list) or not source_event
                    or source_event == known.get("source_event"))):
                return "DUPLICATE", known["receipts"]
        previous = prior["snapshot"] if prior else None
        suffix = (entries[len(previous):] if can_append and isinstance(previous, list)
                  and len(entries) > len(previous) and entries[:len(previous)] == previous else [])
        if not check_capacity():
            return "QUEUE_FULL", []
        pending = []
        fallback_event = entries[-1].get("event_id") if can_append else source_event
        for entry in suffix or [{"text": parsed["content"], "event_id": fallback_event}]:
            item = dict(parsed)
            item.pop("notification_snapshot", None)
            if suffix:
                entry_parsed = parse_entry(entry["text"])
                item.update(content=entry_parsed["content"], message_type=entry_parsed["message_type"])
            event = entry.get("event_id")
            item.update(message_object_id=ObjectId(), capture_id=str(uuid4()),
                        auto_capture_eligible=bool(suffix and event and parsed["auto_capture_eligible"]),
                        snapshot_event_id=event)
            item["notification_id"] = item["capture_id"]
            pending.append(item)
        version = (prior or {}).get("version", 0) + 1
        state = {"_id": key, "version": version, "conversation_id": conversation_id, "slot": list(slot),
                 "snapshot": current, "raw_text_lines": raw, "source_event": source_event,
                 "pending": pending, "recent": history[:4]}
        if prior:
            if not db.notification_snapshots.replace_one({"_id": key, "version": prior["version"]}, state).matched_count:
                continue
        else:
            try:
                db.notification_snapshots.insert_one(state)
            except DuplicateKeyError:
                continue
        return ("APPENDED" if suffix else "REVIEW"), materialize(state)
    return "BUSY", []
