"""Canonical tag references and repair of references issued without a package."""
import base64
import logging
import os
import re
from datetime import datetime, timezone

from pymongo.errors import DuplicateKeyError

from config.database import database as db

logger = logging.getLogger(__name__)
PACKAGES = ("com.whatsapp", "com.whatsapp.w4b")
LEGACY_REFERENCE = re.compile(r"wa:([A-Za-z0-9_-]+):None:tag:[A-Za-z0-9_-]+")


def package_from_notification_key(metadata):
    key, tag = metadata.get("notification_key"), metadata.get("notification_tag")
    if not isinstance(key, str) or not isinstance(tag, str):
        return None
    parts = key.split("|", 3)
    if len(parts) != 4:
        return None
    user, package, slot, suffix = parts
    key_tag, _, uid = suffix.rpartition("|")
    if (package in PACKAGES and key_tag == tag and user.isascii() and user.isdecimal()
            and uid.isascii() and uid.isdecimal() and re.fullmatch(r"-?[0-9]+", slot)
            and str(metadata.get("android_notification_id", slot)) == slot):
        return package
    return None


def account_namespace():
    value = os.getenv("WHATSAPP_ACCOUNT_NAMESPACE", "default")
    return value if re.fullmatch(r"[A-Za-z0-9_-]+", value) else "default"


def tag_reference(namespace, package, tag):
    encoded = base64.urlsafe_b64encode(str(tag).encode("utf-8")).decode("ascii").rstrip("=")
    return f"wa:{namespace}:{package}:tag:{encoded}"


def repair_legacy_notification_identities():
    """Repair independently proven identities before accepting new captures."""
    for conversation in db.conversations.find({"$or": [
        {"conversation_name": {"$regex": "^ref:wa:[^:]+:None:tag:"}},
        {"legacy_recipient_reference": {"$exists": True}},
    ]}):
        cid = conversation["_id"]
        legacy = conversation.get("legacy_recipient_reference", conversation["conversation_name"][4:])
        match = LEGACY_REFERENCE.fullmatch(legacy)
        if not match:
            continue
        namespace = match[1]
        scope = {"conversation_id": cid, "recipient_reference": legacy}
        # A staged legacy capture must be materialized before the repair.
        if db.notification_dedup.find_one({"conversation_id": cid, "pending_capture.recipient_reference": legacy}):
            continue
        sources = list(db.messages.find(scope, {"device_notification": 1}))
        proven = set()
        for source in sources:
            metadata = source.get("device_notification") or {}
            package = package_from_notification_key(metadata)
            tag = metadata.get("notification_tag")
            if (not package or metadata.get("package_name") not in (None, package)
                    or tag_reference(namespace, "None", tag) != legacy):
                break
            proven.add((package, tag_reference(namespace, package, tag)))
        else:
            if len(proven) != 1:
                continue
            package, reference = proven.pop()
            current_name = conversation["conversation_name"]
            if current_name not in ("ref:" + legacy, "ref:" + reference):
                continue
            try:
                renamed = db.conversations.update_one({"_id": cid, "conversation_name": current_name},
                    {"$set": {"conversation_name": "ref:" + reference, "legacy_recipient_reference": legacy}})
            except DuplicateKeyError:
                logger.warning("Legacy recipient repair skipped for %s due to a canonical identity conflict", cid)
                continue
            if not renamed.matched_count:
                continue

            # Issued dispatches retain their original identity and cannot be
            # silently reissued. Pending drafts still require explicit approval.
            db.reply_drafts.update_many({**scope, "delivery_status": "QUEUED"},
                {"$set": {"delivery_status": "CANCELLED", "failure_reason": "Recipient identity corrected",
                          "updated_at": datetime.now(timezone.utc)}})
            db.reply_drafts.update_many({**scope, "approval_status": "PENDING_APPROVAL",
                                         "dispatch_id": {"$exists": False}},
                {"$set": {"recipient_reference": reference, "device_notification.package_name": package,
                          "automatic_candidate": False}, "$inc": {"version": 1}})
            db.messages.update_many(scope, {"$set": {"recipient_reference": reference,
                                                     "device_notification.package_name": package}})
            logger.info("Repaired legacy notification recipient for conversation %s", cid)
