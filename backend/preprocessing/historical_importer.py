"""Parser and preview/commit helpers for WhatsApp exported text chats."""
import hashlib
import re
from datetime import datetime

from repositories.conversation_repository import get_or_create_conversation
from repositories.vector_job_repository import enqueue_vector_index
from config.database import messages_collection

HEADER = re.compile(
    r"^[\ufeff\u200e\u200f]*\[?(\d{1,2}/\d{1,2}/\d{2,4}|\d{4}-\d{1,2}-\d{1,2}),\s*"
    r"(\d{1,2}:\d{2}(?::\d{2})?(?:\s*[ap]m)?)(?:\]\s*|\s*-\s*)(.*)$", re.I
)
MEDIA = re.compile(
    r"<media omitted>|(?:image|video|audio|voice message|sticker|gif|document|contact card|media) omitted"
    r"|<attached: [^<>\n]+>|[^\n]+\.\w+ \(file attached\)", re.I
)
DELETED = re.compile(r"(?:this message was deleted|you deleted this message)\.?", re.I)
BLOCK = re.compile(r"You (?:un)?blocked this (?:contact|business|number)\.?(?: Tap to unblock\.?)?", re.I)
ENCRYPTION = re.compile(
    r"Messages and calls are end-to-end encrypted\.?"
    r"(?: (?:Only people in this chat can read, listen to, or share them|"
    r"No one outside of this chat, not even WhatsApp, can read or listen to them)\.)?"
    r"(?: (?:\*Learn more\*|Learn more|(?:Tap|Click) (?:for more info|to learn more))\.?)?", re.I
)


def _parse_datetime(date_text, time_text, date_format):
    formats = ("%d/%m/%Y", "%m/%d/%Y")
    if "-" in date_text:
        formats = ("%Y-%m-%d",)
    elif date_format == "month_first":
        formats = formats[::-1]
    clock = "%H:%M:%S" if time_text.count(":") == 2 else "%H:%M"
    if time_text[-1].isalpha():
        clock = clock.replace("%H", "%I") + "%p"
        time_text = time_text[:-2].rstrip() + time_text[-2:]
    for fmt in formats:
        if "/" in date_text and len(date_text.split("/")[-1]) == 2:
            fmt = fmt.replace("%Y", "%y")
        try:
            return datetime.strptime(f"{date_text} {time_text}", f"{fmt} {clock}")
        except ValueError:
            continue
    return None


def parse_chat(text, date_format="day_first"):
    records = []
    for line in text.splitlines():
        match = HEADER.match(line)
        timestamp = match and _parse_datetime(match[1], match[2], date_format)
        if timestamp:
            sender, separator, body = match[3].partition(":")
            records.append({"received_at": timestamp,
                            "sender_name": sender.strip() if separator else None,
                            "content": body.removeprefix(" ") if separator else match[3],
                            "message_type": "TEXT"})
        elif records:
            records[-1]["content"] += "\n" + line
    return records


def _removal_reason(record):
    # Normalize export formatting only for comparison.
    body = record["content"].replace("\u200e", "").replace("\u200f", "").strip()
    if MEDIA.fullmatch(body):
        return "media_only"
    if DELETED.fullmatch(body):
        return "deleted"
    if BLOCK.fullmatch(body):
        return "block_unblock"
    if ENCRYPTION.fullmatch(body):
        return "encryption"
    if not record["sender_name"]:
        return "system"
    return None


def clean_chat(parsed):
    removed = dict(system=0, media_only=0, deleted=0, block_unblock=0, encryption=0)
    kept = []
    for record in parsed:
        reason = _removal_reason(record)
        if reason:
            removed[reason] += 1
        else:
            kept.append(record)
    return kept, {"parsed": len(parsed), "kept": len(kept),
                  "removed": sum(removed.values()), "removed_by_category": removed}


def preview_chat(text, account_owner_names=(), date_format="day_first"):
    owners = {name.strip().casefold() for name in account_owner_names}
    records, report = clean_chat(parse_chat(text, date_format=date_format))
    for record in records:
        record["direction"] = "outgoing" if record["sender_name"].casefold() in owners else "incoming"
    return {"message_count": len(records), "messages": records, "cleaning_report": report,
            "senders": sorted({item["sender_name"] for item in records})}


def _fingerprint(conversation_id, record, source_name):
    value = "|".join([str(conversation_id), source_name, record["received_at"].isoformat(),
                      record["sender_name"], record["content"]])
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def commit_preview(preview, conversation_type, conversation_name, source_name,
                   confirmed=False, target_id=None):
    if not confirmed:
        raise ValueError("Historical import requires explicit confirmation")
    if not preview.get("messages"):
        return {"inserted": 0, "duplicates": 0}
    conversation_id = target_id or get_or_create_conversation(
        conversation_type, conversation_name, preview["messages"][0]["received_at"])
    inserted = duplicates = 0
    for record in preview["messages"]:
        fingerprint = _fingerprint(conversation_id, record, source_name)
        document = {**record, "conversation_id": conversation_id,
                    "source": "whatsapp_export", "source_name": source_name,
                    "record_kind": "historical_import", "outgoing_verified": False,
                    "capture_provenance": {"source": "whatsapp_export", "completeness": "UNKNOWN",
                        "reason": "An imported export may cover only a selected date range or device archive."},
                    "import_fingerprint": fingerprint}
        result = messages_collection.update_one(
            {"import_fingerprint": fingerprint}, {"$setOnInsert": document}, upsert=True)
        if result.upserted_id:
            inserted += 1
            enqueue_vector_index(result.upserted_id, conversation_id)
        else:
            duplicates += 1
    from intelligence.communication_style import analyze_outgoing_style
    from repositories.context_provenance_repository import add_capture_source
    add_capture_source(conversation_id, "whatsapp_export", "UNKNOWN",
        "Imported exports may omit messages outside the supplied archive.")
    from config.database import contact_profiles_collection
    outgoing = messages_collection.find({"conversation_id": conversation_id,
                                         "direction": "outgoing", "source": "whatsapp_export"})
    style = analyze_outgoing_style(outgoing.sort("received_at", -1).limit(200))
    if style:
        contact_profiles_collection.update_one(
            {"conversation_id": conversation_id},
            {"$set": {"imported_style": style}}, upsert=True)
    return {"inserted": inserted, "duplicates": duplicates}
