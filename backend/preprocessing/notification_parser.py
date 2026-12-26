import re
from datetime import datetime
from datetime import timezone

SYSTEM_TITLES = {"whatsapp", "whatsapp business", "you got a reply", "mentioned you", "mentioned all", "mentioned you in the chat"}
SYSTEM_MESSAGES = (
    "checking for new messages", "you may have new messages", "connecting",
    "reconnecting", "whatsapp is running in the background", "whatsapp web",
    "linked device", "backup", "restore", "sending", "downloading", "uploading",
)

def _generic_title(value):
    return re.sub(r"^[^\w]+", "", str(value or "")).casefold().strip()

def filter_notification(msg):
    title = _generic_title(msg.get("sender"))
    body = str(msg.get("message") or "").strip()
    low = body.casefold()
    if title in {"whatsapp", "whatsapp business"} and low.rstrip(".…") in SYSTEM_MESSAGES:
        return {"ignored": True, "reason": "whatsapp_system_notification"}
    if title in {"whatsapp", "whatsapp business"} and re.fullmatch(r"\d+ messages? from \d+ chats?", low):
        return {"ignored": True, "reason": "notification_summary"}
    if title in {"whatsapp", "whatsapp business"} and re.fullmatch(
            r"(?:backing up messages|restoring messages|downloading media|uploading media|sending messages)(?:\s*[-:]?\s*\d{1,3}%)?|whatsapp web is (?:active|connected)|linked device (?:connected|disconnected)", low):
        return {"ignored": True, "reason": "whatsapp_system_progress"}
    return {"ignored": False, "reason": None, "system_title": title in SYSTEM_TITLES}

def notification_parser(msg, received_at=None):
    # Some Android notifications use an app/summary title and embed the
    # actual personal sender in the body. Keep the caller's raw payload intact.
    msg = dict(msg)
    message = msg["message"]
    title = msg["sender"].strip()
    generic = _generic_title(title)
    if generic in SYSTEM_TITLES:
        embedded = re.match(r"^([^:\r\n]{1,120}):[ \t]+(\S[\s\S]*)$", msg["message"])
        if embedded:
            sender, content = embedded.groups()
            sender = sender.strip()
            if sender and sender.casefold() not in {"http", "https", "whatsapp", "whatsapp business"}:
                return {
                    "sender_type": "UNRESOLVED",
                    "unresolved_identity": True,
                    "sender_name": sender,
                    "message_type": notification_parser({"sender": sender.replace(":", ""), "message": content})["message_type"],
                    "content": content,
                    "notification_metadata": {"system_title": generic,
                                               "quoted_reply": generic == "you got a reply",
                                               "mention": generic in {"mentioned you", "mentioned all", "mentioned you in the chat"},
                                               "unresolved": True},
                    "notification_count": None,
                    "received_at": received_at or datetime.now(timezone.utc),
                }
    if generic in SYSTEM_TITLES:
        return {"sender_type": "UNRESOLVED", "sender_name": None,
                "message_type": notification_parser({"sender": "Unknown sender", "message": message})["message_type"], "content": message,
                "unresolved_identity": True,
                "notification_metadata": {"system_title": generic, "unresolved": True,
                                          "quoted_reply": generic == "you got a reply",
                                          "mention": generic.startswith("mentioned")},
                "notification_count": None, "received_at": received_at or datetime.now(timezone.utc)}
    # Store UTC-aware datetimes so MongoDB and all consumers use one time standard.
    received_at = received_at or datetime.now(timezone.utc)
    message_type = ""
    match = re.search(r"\((\d+) messages?\)",msg["sender"])
    count = int(match.group(1)) if match else None

    if "①" in message and "photo" in message.casefold():
        message_type = "PHOTO_IN_ONCE"
    elif "①" in message and "video" in message.casefold():
        message_type = "VIDEO_IN_ONCE"
    elif "①" in message and "voice" in message.casefold():
        message_type = "VOICE_IN_ONCE"
    elif "📷" in message:
        message_type = "PHOTO"
    elif "🎥" in message:
        message_type = "VIDEO"
    elif "①" in message and "photo" in message:
        message_type = "PHOTO_IN_ONCE"
    elif "①" in message and "video" in message:
        message_type = "VIDEO_IN_ONCE"
    elif "①" in message and "voice" in message:
        message_type = "VOICE_IN_ONCE"
    elif "Incoming video call" in message or "Missed video call" in message:
        message_type = "VIDEO_CALL"
    elif "Incoming voice call" in message or "Missed voice call" in message:
            message_type = "VOICE_CALL"
    elif message == "Calling…" or message == "Ringing…":
        message_type = "CALL_EVENT"
    elif message == "💟 Sent a sticker":
        message_type = "STICKER"
    elif message == "👾 Sent a GIF":
        message_type = "GIF"
    elif "🎤" in message:
        message_type = "VOICE_MESSAGE"
    else:
        message_type = "TEXT"

    if ":" in msg["sender"]:
        temp = msg["sender"].split(":",1)
        sender_type = "GROUP"
        group_name = re.sub(r"\s*\(\d+ messages?\)$", "", temp[0].strip())
        sender_name = temp[1].strip()
        obj = {
                "sender_type": sender_type,
                "group_name" : group_name,
                "sender_name" : sender_name,
                "message_type" : message_type,
                "content" : msg["message"],
                "notification_count":count,
                "received_at": received_at,
            }
        return obj

    else:
        sender_type = "PERSONAL"
        sender_name = re.sub(r"\s*\(\d+ messages?\)$", "",msg["sender"].strip())
        obj = {
                "sender_type": sender_type,
                "sender_name" : sender_name,
                "message_type" : message_type,
                "content" : message,
                "notification_count":count,
                "received_at": received_at,
            }
        return obj
