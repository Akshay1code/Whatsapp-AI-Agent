from datetime import datetime, timezone

from config.database import contact_profiles_collection

RELATIONSHIPS = {"FRIEND", "FAMILY", "PROFESSIONAL", "ACADEMIC", "UNKNOWN"}


def get_profile(conversation_id):
    return contact_profiles_collection.find_one({"conversation_id": conversation_id})


def upsert_profile(conversation_id, values):
    allowed = {"relationship_type", "preferred_language", "communication_style",
               "commonly_discussed_topics", "auto_reply_allowed", "user_verified", "reply_allowed", "group_allowed"}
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
