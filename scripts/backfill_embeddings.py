"""Idempotently index eligible existing Mongo messages in small batches."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "backend"))

from config.database import messages_collection
from repositories.vector_repository import upsert_message
from services.vector_index_service import eligible_message


def backfill(batch_size=50):
    cursor = messages_collection.find({}).batch_size(batch_size)
    indexed = skipped = failed = 0
    batch = []
    for message in cursor:
        batch.append(message)
        if len(batch) == batch_size:
            i, s, f = _process(batch)
            indexed += i; skipped += s; failed += f; batch = []
    if batch:
        i, s, f = _process(batch)
        indexed += i; skipped += s; failed += f
    return {"indexed": indexed, "skipped": skipped, "failed": failed}


def _process(messages):
    indexed = skipped = failed = 0
    for message in messages:
        if not eligible_message(message):
            skipped += 1
            continue
        try:
            upsert_message(message); indexed += 1
        except Exception:
            failed += 1
    return indexed, skipped, failed


if __name__ == "__main__":
    print(backfill())
