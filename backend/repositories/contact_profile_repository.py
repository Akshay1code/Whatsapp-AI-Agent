from datetime import datetime, timezone

from pymongo.errors import DuplicateKeyError

from config.database import contact_profiles_collection, database as db
from repositories.conversation_repository import get_or_create_conversation

RELATIONSHIPS = {"FRIEND", "FAMILY", "PROFESSIONAL", "ACADEMIC", "UNKNOWN"}


def get_profile(conversation_id):
    return contact_profiles_collection.find_one({"conversation_id": conversation_id})


def ensure_contact(reference, display, stamp):
    """Reserve the same profile key a future personal conversation will use."""
    cid = get_or_create_conversation("PERSONAL", "ref:" + reference, stamp, identity_only=True)
    db.conversations.update_one({"_id": cid, "display_name": {"$exists": False}},
                                {"$set": {"display_name": display}})
    ensure_contact_profile(cid, stamp)
    return cid


def ensure_contact_profile(cid, stamp):
    try:
        contact_profiles_collection.update_one({"conversation_id": cid}, {"$setOnInsert": {
            "user_verified": False, "auto_reply_allowed": False, "updated_at": stamp}}, upsert=True)
    except DuplicateKeyError:
        if not get_profile(cid):
            raise


def record_group_membership(group_id, contact_id, display, stamp):
    identity = {"group_id": group_id, "contact_id": contact_id}
    update = {"$set": {"display_name": display}, "$max": {"last_seen_at": stamp}}
    try:
        db.group_memberships.update_one(identity, update, upsert=True)
    except DuplicateKeyError:
        db.group_memberships.update_one(identity, update)


def associated_groups(contact_id):
    ids = db.group_memberships.distinct("group_id", {"contact_id": contact_id})
    return list(db.conversations.find({"_id": {"$in": ids}},
                     {"display_name": 1, "conversation_name": 1}).sort("display_name", 1))


def verification_status(profile):
    return "VERIFIED" if (profile or {}).get("user_verified") is True else "UNVERIFIED"


def reply_mode(profile):
    if profile.get("reply_allowed") is not True:
        return "DISABLED"
    if profile.get("auto_reply_allowed") is True and profile.get("auto_reply_enabled_at"):
        return "AUTOMATIC_REPLY"
    return "HUMAN_APPROVAL"


def upsert_profile(conversation_id, values):
    allowed = {"relationship_type", "preferred_language", "communication_style",
               "contact_tag", "address_as", "shared_fact_ids",
               "commonly_discussed_topics", "auto_reply_allowed", "user_verified", "reply_allowed", "group_allowed",
               "auto_reply_enabled_at", "auto_reply_cooldown_seconds", "auto_reply_hourly_limit"}
    update = {key: value for key, value in values.items() if key in allowed}
    if update.get("relationship_type") not in (None, *RELATIONSHIPS):
        raise ValueError("invalid relationship_type")
    update["updated_at"] = datetime.now(timezone.utc)
    contact_profiles_collection.update_one(
        {"conversation_id": conversation_id},
        {"$set": update, "$setOnInsert": {"conversation_id": conversation_id,
            **{key: False for key in ("auto_reply_allowed", "user_verified") if key not in update}}},
        upsert=True,
    )
    return get_profile(conversation_id)
