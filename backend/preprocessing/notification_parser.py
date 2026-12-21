import re
from datetime import datetime
from datetime import timezone

def notification_parser(msg):
    # Store UTC-aware datetimes so MongoDB and all consumers use one time standard.
    received_at = datetime.now(timezone.utc)
    message = msg["message"]
    message_type = ""
    match = re.search(r"\((\d+) messages?\)",msg["sender"])
    count = int(match.group(1)) if match else None

    if "📷" in message:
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
