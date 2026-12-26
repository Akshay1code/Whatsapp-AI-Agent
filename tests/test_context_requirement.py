import pytest
from intelligence.context_requirement import decide, calculate


@pytest.mark.parametrize("text", ["Bhai H2SO4 ka full form bata", "India ki capital kya hai?", "What is 7 plus 5?", "hello", "भारत की राजधानी", "Hey, how are you?", "kaise ho?", "कैसे हो?"])
def test_public_routes(text):
    assert decide(text).decision == "NOT_REQUIRED"


@pytest.mark.parametrize("text", ["Kal apan kidhar gaye the?", "Are we available tomorrow?", "मेरा काम पूरा हुआ?"])
def test_private_routes(text):
    assert decide(text).decision == "REQUIRED"


def test_safe_calculator():
    assert calculate("What is 7 plus 5?") == "12"
    assert calculate("3 * 4") == "12"
    assert calculate("What is 7 PLUS 5?") == "12"
    assert calculate("__import__('os').system('anything')") is None


def test_named_person_system_phrase_preserved():
    from preprocessing.notification_parser import filter_notification
    assert not filter_notification({"sender": "Atharva", "message": "Connecting"})["ignored"]
