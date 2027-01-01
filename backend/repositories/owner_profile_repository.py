from datetime import datetime, timezone
from uuid import uuid4

from config.database import owner_profiles_collection

OWNER_ID = "local-owner"
STATUSES = {"CONFIRMED", "INFERRED", "DISABLED"}


def active_preferences():
    now = datetime.now(timezone.utc)
    for item in get_owner_profile().get("preferences", []):
        expiry = item.get("expires_at")
        if expiry and (expiry if expiry.tzinfo else expiry.replace(tzinfo=timezone.utc)) <= now:
            continue
        if item.get("status") == "CONFIRMED":
            yield item


def get_owner_profile():
    return owner_profiles_collection.find_one({"owner_id": OWNER_ID}) or {
        "owner_id": OWNER_ID, "preferences": [], "temporary_instructions": [],
        "feedback_history": [],
    }


def save_preference(value, *, status="CONFIRMED", source="owner_edit", confidence=1.0,
                    expires_at=None, preference_id=None, category="general"):
    value = str(value or "").strip()
    if not value or len(value) > 500 or status not in STATUSES or not 0 <= float(confidence) <= 1:
        raise ValueError("Invalid preference")
    now = datetime.now(timezone.utc)
    profile = get_owner_profile()
    items = list(profile.get("preferences", []))
    target = next((item for item in items if item.get("id") == preference_id), None)
    if target and target.get("status") == "CONFIRMED" and status == "INFERRED":
        raise ValueError("Inferred information cannot replace a confirmed preference")
    history = list(target.get("update_history", [])) if target else []
    if target:
        history.append({"value": target.get("value"), "status": target.get("status"),
                        "source": target.get("source"), "updated_at": target.get("updated_at")})
    record = {
        "id": preference_id or str(uuid4()), "value": value, "status": status,
        "category": str(category)[:40],
        "source": str(source)[:120], "confidence": float(confidence),
        "created_at": target.get("created_at", now) if target else now,
        "updated_at": now, "expires_at": expires_at, "update_history": history,
    }
    if target:
        items[items.index(target)] = record
    else:
        items.append(record)
    owner_profiles_collection.update_one({"owner_id": OWNER_ID},
        {"$set": {"preferences": items, "updated_at": now}, "$setOnInsert": {"owner_id": OWNER_ID}},
        upsert=True)
    return record


def delete_preference(preference_id):
    profile = get_owner_profile()
    items = [item for item in profile.get("preferences", []) if item.get("id") != preference_id]
    if len(items) == len(profile.get("preferences", [])):
        return False
    owner_profiles_collection.update_one({"owner_id": OWNER_ID}, {"$set": {"preferences": items,
        "updated_at": datetime.now(timezone.utc)}})
    return True
