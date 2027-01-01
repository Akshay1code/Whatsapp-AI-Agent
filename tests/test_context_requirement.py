import pytest
from intelligence.context_requirement import decide


@pytest.mark.parametrize("text", ["Kal apan kidhar gaye the?", "Are we available tomorrow?", "मेरा काम पूरा हुआ?"])
def test_private_routes(text):
    assert decide(text).decision == "REQUIRED"


def test_named_person_system_phrase_preserved():
    from preprocessing.notification_parser import filter_notification
    assert not filter_notification({"sender": "Atharva", "message": "Connecting"})["ignored"]
