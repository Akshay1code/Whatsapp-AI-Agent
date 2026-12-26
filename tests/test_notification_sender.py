import pytest
from preprocessing.notification_parser import notification_parser


@pytest.mark.parametrize("title", ["WhatsApp", "WhatsApp Business", "↳ You got a reply"])
def test_embedded_personal_sender(title):
    payload = {"sender": title, "message": "Atharva Bhangale: Hello there"}
    parsed = notification_parser(payload)
    assert parsed["sender_name"] == "Atharva Bhangale"
    assert parsed["sender_type"] == "UNRESOLVED"
    assert parsed["content"] == "Hello there"
    assert payload["message"] == "Atharva Bhangale: Hello there"


def test_group_title_stays_group():
    parsed = notification_parser({"sender": "Study group: Atharva", "message": "Topic: tomorrow"})
    assert parsed["sender_type"] == "GROUP"
    assert parsed["group_name"] == "Study group"
    assert parsed["content"] == "Topic: tomorrow"


def test_regular_personal_message_colon_is_not_sender():
    parsed = notification_parser({"sender": "Atharva", "message": "Reminder: tomorrow"})
    assert parsed["sender_name"] == "Atharva"
    assert parsed["content"] == "Reminder: tomorrow"


def test_generic_without_embedded_name_stays_unresolved():
    parsed = notification_parser({"sender": "WhatsApp", "message": "New message"})
    assert parsed["sender_type"] == "UNRESOLVED"
