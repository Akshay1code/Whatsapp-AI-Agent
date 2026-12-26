from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
from datetime import datetime, timezone, timedelta

from repositories.notification_dedup_repository import reserve


def test_normalized_repeated_notification_is_suppressed():
    cid = uuid4().hex
    assert reserve(cid, "Alice", "TEXT", " Hello   there ")[0] is False
    assert reserve(cid, "Alice", "TEXT", "hello there")[0] is True


def test_sender_and_conversation_identity_are_part_of_key():
    cid = uuid4().hex
    assert reserve(cid, "Alice", "TEXT", "hello")[0] is False
    assert reserve(cid, "Bob", "TEXT", "hello")[0] is False
    assert reserve(uuid4().hex, "Alice", "TEXT", "hello")[0] is False


def test_same_text_from_different_senders_is_stored():
    cid = uuid4().hex
    received = datetime.now(timezone.utc)
    assert reserve(cid, "Alice", "TEXT", "hello", received_at=received)[0] is False
    assert reserve(cid, "Bob", "TEXT", "hello", received_at=received + timedelta(milliseconds=1))[0] is False


def test_same_text_in_a_later_retry_bucket_is_a_new_message():
    cid = uuid4().hex
    received = datetime.now(timezone.utc)
    assert reserve(cid, "Alice", "TEXT", "hello", received_at=received)[0] is False
    assert reserve(cid, "Alice", "TEXT", "hello", received_at=received + timedelta(seconds=6))[0] is False


def test_concurrent_retries_have_one_owner():
    cid = uuid4().hex
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: reserve(cid, "Alice", "TEXT", "hello")[0], range(8)))
    assert results.count(False) == 1
    assert results.count(True) == 7
