from uuid import uuid4
from datetime import datetime, timezone
from repositories.conversation_repository import resolve_notification_conversation as resolve
from repositories.contact_profile_repository import upsert_profile, get_profile
from config.database import conversations_collection


def test_personal_verification_persists():
    name = uuid4().hex
    first = resolve("PERSONAL", name, datetime.now(timezone.utc))
    upsert_profile(first, {"user_verified": True, "reply_allowed": True})
    second = resolve("PERSONAL", name, datetime.now(timezone.utc))
    assert first == second
    assert get_profile(second)["user_verified"] is True
    assert get_profile(second)["reply_allowed"] is True


def test_groups_and_personal_are_separate():
    name = uuid4().hex
    stamp = datetime.now(timezone.utc)
    group = resolve("GROUP", name, stamp)
    upsert_profile(group, {"user_verified": True, "group_allowed": True})
    assert resolve("GROUP", name, stamp) == group
    assert resolve("PERSONAL", name, stamp) != group
    assert get_profile(group)["group_allowed"] is True


def test_generic_titles_and_device_references():
    stamp = datetime.now(timezone.utc)
    assert resolve("PERSONAL", "WhatsApp", stamp) != resolve("PERSONAL", "WhatsApp", stamp)
    ref = uuid4().hex
    assert resolve("PERSONAL", "Name", stamp, ref) == resolve("PERSONAL", "Changed", stamp, ref)
    assert resolve("PERSONAL", "Name", stamp, uuid4().hex) != resolve("PERSONAL", "Name", stamp, ref)


def test_existing_verified_record_wins_over_old_duplicates():
    name = uuid4().hex
    ids = [conversations_collection.insert_one({
        "conversation_type": "PERSONAL", "conversation_name": "unbound:" + uuid4().hex,
        "display_name": name}).inserted_id for _ in range(2)]
    upsert_profile(ids[0], {"user_verified": True, "reply_allowed": True})
    assert resolve("PERSONAL", name, datetime.now(timezone.utc)) == ids[0]
    upsert_profile(ids[1], {"user_verified": True})
    assert resolve("PERSONAL", name, datetime.now(timezone.utc)) not in ids
