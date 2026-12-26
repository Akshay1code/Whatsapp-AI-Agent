import pytest
from preprocessing.notification_parser import filter_notification, notification_parser


@pytest.mark.parametrize("body", ["Checking for new messages", "You may have new messages",
                                   "Connecting", "WhatsApp is running in the background",
                                   "5 messages from 3 chats"])
def test_system_notifications_are_ignored(body):
    assert filter_notification({"sender": "WhatsApp", "message": body})["ignored"]


def test_similar_real_message_is_preserved():
    assert not filter_notification({"sender": "Atharva", "message": "Checking for new messages tomorrow"})["ignored"]


def test_reply_extracts_real_sender_and_metadata():
    p = notification_parser({"sender": "↳ You got a reply", "message": "Atharva Bhangale: aree hame obsession dekhi thi naa"})
    assert p["sender_name"] == "Atharva Bhangale"
    assert p["content"] == "aree hame obsession dekhi thi naa"
    assert p["notification_metadata"]["quoted_reply"] is True


def test_mention_without_sender_stays_unresolved():
    p = notification_parser({"sender": "Mentioned you", "message": "A group mention"})
    assert p["sender_type"] == "UNRESOLVED"
    assert p["notification_metadata"]["unresolved"] is True
