"""Deterministic, owner-confirmed temporary instruction extraction and resolution."""
import re
import unicodedata
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from uuid import uuid4
from typing import Literal
from pydantic import BaseModel, Field, ValidationError

from config.database import owner_profiles_collection
from config.buffer_settings import ENABLE_OWNER_CONTEXT
from repositories.owner_profile_repository import OWNER_ID, get_owner_profile

IST = ZoneInfo("Asia/Kolkata")
ACTIVE = "ACTIVE"


class InstructionSpec(BaseModel):
    action: Literal["ACCEPT", "DECLINE"]
    activity: str = Field(min_length=1, max_length=80)
    contact_name: str | None = None
    start_date: date
    end_date: date | None = None
    timezone: Literal["Asia/Kolkata"]
    original_text: str = Field(min_length=1, max_length=1000)
    scope: str
    is_exception: bool
    owner_confirmed: Literal[True]


def _norm(value):
    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return re.sub(r"[^\w\s]", " ", value, flags=re.UNICODE).strip()


def _local_day(now=None):
    current = now or datetime.now(IST)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(IST).date()


def _canonical_contact_name(message):
    """Use stored conversation identity for persisted messages, not text labels."""
    conversation_id = message.get("conversation_id")
    try:
        from bson import ObjectId
        from config.database import conversations_collection
        from pymongo.errors import PyMongoError
        if ObjectId.is_valid(conversation_id):
            conversation = conversations_collection.find_one({"_id": ObjectId(conversation_id)})
            return str((conversation or {}).get("conversation_name") or "")
    except PyMongoError:
        return ""
    except (TypeError, ValueError):
        return ""
    return str(message.get("sender_name") or "")


def _week_bounds(day):
    monday = day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=6)


def _resolve_day(raw, today):
    value = _norm(raw)
    if re.search(r"\b(?:kal|tomorrow)\b", value):
        return today + timedelta(days=1)
    if re.search(r"\b(?:aaj|today)\b", value):
        return today
    if value in {"kal", "tomorrow"}:
        return today + timedelta(days=1)
    if value in {"aaj", "today"}:
        return today
    weekdays = {"monday": 0, "mon": 0, "tuesday": 1, "tue": 1,
                "wednesday": 2, "wed": 2, "thursday": 3, "thu": 3,
                "friday": 4, "fri": 4, "saturday": 5, "sat": 5,
                "sunday": 6, "sun": 6}
    for name, weekday in weekdays.items():
        if re.search(rf"\b{name}\b", value):
            delta = (weekday - today.weekday()) % 7
            return today + timedelta(days=delta)
    return None


def extract_instruction(text, *, now=None):
    """Return a typed extraction or an explicit clarification; never guesses scope."""
    original = str(text or "").strip()
    if not original or len(original) > 1000:
        return {"status": "CLARIFICATION_REQUIRED", "question": "What should I do, and for whom or until when?"}
    normalized = _norm(original)
    today = _local_day(now)
    if re.search(r"\b(?:auto reply|automatic replies|permission|allow replies|send without approval)\b", normalized):
        return {"status": "CONFIRMATION_REQUIRED",
                "question": "This changes reply permissions. Confirm the exact contact and permission in Settings."}
    start = end = None
    if re.search(r"\b(?:iss|is) hafte\b|\bthis week\b", normalized):
        start, end = _week_bounds(today)
    else:
        day = _resolve_day(normalized, today)
        if day:
            start = end = day
    if re.search(r"\b(?:bahar hu|out all day|away all day)\b", normalized):
        if start is None:
            return {"status": "CLARIFICATION_REQUIRED", "question": "Which day should I mark you as unavailable?"}
        action, activity, contact = "DECLINE", "*", None
    else:
        known_activities = ("cricket", "football", "tennis", "badminton", "movie", "dinner", "meeting", "game")
        activity = next((name for name in known_activities if re.search(rf"\b{name}\b", normalized)), None)
        contact_match = re.search(r"\b([a-z][a-z'-]{1,30})\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|wed|thu|fri|sat|sun)\b", normalized)
        if not contact_match:
            contact_match = re.search(r"\b([a-z][a-z'-]{1,30})\s+(?:ke liye|on|for)\b", normalized)
        contact_candidate = contact_match.group(1).casefold() if contact_match else None
        contact = contact_candidate.title() if contact_candidate and contact_candidate != activity else None
        says_no = bool(re.search(r"\b(?:mana kar|decline|say no|reject)\w*\b", normalized))
        says_yes = bool(re.search(r"\b(?:haa|haan|yes|accept)\b", normalized))
        if says_no:
            action = "DECLINE"
        elif says_yes:
            action = "ACCEPT"
        else:
            return {"status": "CLARIFICATION_REQUIRED", "question": "Should I accept or decline, and what activity or contact does this cover?"}
        if not activity and not contact:
            return {"status": "CLARIFICATION_REQUIRED", "question": "Which activity or contact should this instruction cover?"}
    if start is None:
        # A specific accept/decline instruction with a contact/activity is persistent
        # until superseded; the owner can revoke it explicitly.
        start = today
    spec = {"action": action, "activity": activity or "*", "contact_name": contact,
        "start_date": start.isoformat(), "end_date": end.isoformat() if end else None,
        "timezone": "Asia/Kolkata", "original_text": original,
        "scope": "CONTACT_AND_DATE" if contact and end else "CONTACT" if contact else "ACTIVITY_AND_DATE" if end else "ACTIVITY",
        "is_exception": bool(contact and end), "owner_confirmed": True}
    try:
        normalized_spec = InstructionSpec.model_validate(spec).model_dump(mode="json")
    except ValidationError:
        return {"status": "CLARIFICATION_REQUIRED", "question": "I could not safely extract the instruction. Please clarify its action and scope."}
    return {"status": "READY", "instruction": normalized_spec}


def create_instruction(values):
    action = values.get("action")
    activity = str(values.get("activity") or "*").strip().casefold()
    contact = values.get("contact_name")
    start_date = date.fromisoformat(values["start_date"]) if values.get("start_date") else _local_day()
    end_date = date.fromisoformat(values["end_date"]) if values.get("end_date") else None
    if action not in {"ACCEPT", "DECLINE"} or not activity or (end_date and end_date < start_date):
        raise ValueError("Invalid instruction scope")
    now = datetime.now(timezone.utc)
    item = {"id": str(uuid4()), "action": action, "activity": activity,
            "contact_name": str(contact).strip() if contact else None,
            "start_date": start_date.isoformat(), "end_date": end_date.isoformat() if end_date else None,
            "timezone": "Asia/Kolkata", "original_text": str(values.get("original_text") or "").strip()[:1000],
            "scope": "CONTACT_AND_DATE" if contact and end_date else "CONTACT" if contact else "ACTIVITY_AND_DATE" if end_date else "ACTIVITY",
            "is_exception": bool(values.get("is_exception") or (contact and end_date)),
            "owner_confirmed": bool(values.get("owner_confirmed", True)),
            "status": ACTIVE, "created_at": now, "updated_at": now,
            "expires_at": datetime.combine(end_date, time.max, IST).astimezone(timezone.utc) if end_date else None,
            "update_history": []}
    profile = get_owner_profile()
    items = list(profile.get("temporary_instructions", []))
    for previous in items:
        if (previous.get("status") == ACTIVE and previous.get("activity") == activity and
                previous.get("contact_name") == item["contact_name"] and
                previous.get("start_date") == item["start_date"] and
                previous.get("end_date") == item["end_date"]):
            previous.setdefault("update_history", []).append({"status": previous.get("status"),
                "action": previous.get("action"), "updated_at": previous.get("updated_at")})
            previous.update(status="SUPERSEDED", superseded_by=item["id"], updated_at=now)
    items.append(item)
    owner_profiles_collection.update_one({"owner_id": OWNER_ID},
        {"$set": {"temporary_instructions": items, "updated_at": now}, "$setOnInsert": {"owner_id": OWNER_ID}}, upsert=True)
    return item


def update_instruction(instruction_id, values):
    profile = get_owner_profile()
    items = list(profile.get("temporary_instructions", []))
    target = next((item for item in items if item.get("id") == instruction_id), None)
    if not target:
        return None
    merged = {**target, **values}
    if merged.get("action") not in {"ACCEPT", "DECLINE"} or not merged.get("activity"):
        raise ValueError("Invalid instruction")
    start = date.fromisoformat(merged["start_date"]) if merged.get("start_date") else _local_day()
    end = date.fromisoformat(merged["end_date"]) if merged.get("end_date") else None
    if end and end < start:
        raise ValueError("Invalid instruction date range")
    revised = {**merged, "start_date": start.isoformat(), "end_date": end.isoformat() if end else None,
               "updated_at": datetime.now(timezone.utc),
               "expires_at": datetime.combine(end, time.max, IST).astimezone(timezone.utc) if end else None,
               "update_history": list(target.get("update_history", [])) + [{key: target.get(key) for key in
                   ("action", "activity", "contact_name", "start_date", "end_date", "original_text", "status", "updated_at")}],
               "scope": "CONTACT_AND_DATE" if merged.get("contact_name") and end else "CONTACT" if merged.get("contact_name") else "ACTIVITY_AND_DATE" if end else "ACTIVITY"}
    revised["is_exception"] = bool(merged.get("is_exception") or (merged.get("contact_name") and end))
    items[items.index(target)] = revised
    owner_profiles_collection.update_one({"owner_id": OWNER_ID}, {"$set": {"temporary_instructions": items,
        "updated_at": datetime.now(timezone.utc)}})
    return revised


def revoke_instruction(instruction_id):
    profile = get_owner_profile()
    items = list(profile.get("temporary_instructions", []))
    target = next((item for item in items if item.get("id") == instruction_id), None)
    if not target:
        return False
    target.setdefault("update_history", []).append({key: target.get(key) for key in
        ("action", "activity", "contact_name", "start_date", "end_date", "original_text", "status", "updated_at")})
    target.update(status="REVOKED", revoked_at=datetime.now(timezone.utc),
                  updated_at=datetime.now(timezone.utc))
    owner_profiles_collection.update_one({"owner_id": OWNER_ID}, {"$set": {"temporary_instructions": items,
        "updated_at": datetime.now(timezone.utc)}})
    return True


def list_instructions(now=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    rows = []
    for item in get_owner_profile().get("temporary_instructions", []):
        row = dict(item)
        expiry = row.get("expires_at")
        if expiry and expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if row.get("status") == ACTIVE and expiry and expiry <= now:
            row["status"] = "EXPIRED"
        rows.append(row)
    return rows


def resolve_invitation(*, contact_name, activity, invitation_date, system_allowed=True, now=None):
    """Resolve only confirmed applicable instructions; system policy always wins."""
    if not system_allowed:
        return {"status": "BLOCKED_BY_POLICY", "action": None, "instruction_id": None}
    if isinstance(invitation_date, datetime):
        local = invitation_date.replace(tzinfo=IST) if invitation_date.tzinfo is None else invitation_date.astimezone(IST)
        day = local.date()
    else:
        day = invitation_date
    if not isinstance(day, date):
        return {"status": "CLARIFICATION_REQUIRED", "action": None, "instruction_id": None}
    target_contact = _norm(contact_name)
    target_activity = _norm(activity)
    candidates = []
    today = _local_day(now)
    for item in list_instructions(now=now):
        if item.get("status") != ACTIVE or not item.get("owner_confirmed"):
            continue
        if date.fromisoformat(item["start_date"]) > day or (item.get("end_date") and date.fromisoformat(item["end_date"]) < day):
            continue
        if item.get("activity") != "*" and _norm(item.get("activity")) != target_activity:
            continue
        name = _norm(item.get("contact_name"))
        if name and name != target_contact:
            continue
        start = date.fromisoformat(item["start_date"])
        end = date.fromisoformat(item["end_date"]) if item.get("end_date") else None
        width = (end - start).days if end else 100000
        specificity = (bool(name), item.get("activity") != "*", bool(end), bool(item.get("is_exception")), -width)
        created = item.get("created_at") or datetime.min.replace(tzinfo=timezone.utc)
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        candidates.append((specificity, created, item))
    if not candidates:
        return {"status": "NO_APPLICABLE_INSTRUCTION", "action": None, "instruction_id": None}
    # A confirmed explicit exception outranks wider scope. Recency breaks ties only.
    _, _, winner = max(candidates, key=lambda row: (row[0], row[1]))
    return {"status": "RESOLVED", "action": winner["action"], "instruction_id": winner["id"],
            "contact_name": winner.get("contact_name"), "activity": winner["activity"],
            "invitation_date": day.isoformat(), "reason": "Applicable owner-confirmed instruction"}


def resolve_message_instruction(message, *, system_allowed=True):
    if not ENABLE_OWNER_CONTEXT:
        return {"status": "FEATURE_DISABLED", "action": None, "instruction_id": None}
    text = str(message.get("content") or "")
    normalized = _norm(text)
    received = message.get("received_at") if isinstance(message.get("received_at"), datetime) else None
    if received and received.tzinfo is None:
        received = received.replace(tzinfo=timezone.utc)
    candidates = [item.get("activity") for item in list_instructions(now=received)
                  if item.get("status") == ACTIVE and item.get("owner_confirmed")]
    activity = next((value for value in candidates if value != "*" and
                     re.search(rf"\b{re.escape(_norm(value))}\b", normalized)), None)
    invitation_date = _resolve_day(normalized, _local_day(received) if received else _local_day())
    if activity is None and "*" in candidates:
        activity = "*"
    if activity is None or invitation_date is None:
        return {"status": "NO_APPLICABLE_INSTRUCTION", "action": None, "instruction_id": None}
    return resolve_invitation(contact_name=_canonical_contact_name(message), activity=activity,
                              invitation_date=invitation_date, system_allowed=system_allowed,
                              now=received)


def render_instruction_reply(action, *, language="hinglish", style=""):
    """Render only the resolved commitment, with no invented reason or details."""
    templates = {
        "ACCEPT": {"en": "Yes, let's do it!", "hi": "Haan, chalo!", "hinglish": "Haan, chalo!"},
        "DECLINE": {"en": "Not this time, sorry.", "hi": "Is baar nahi, sorry.", "hinglish": "Is baar nahi, sorry."},
    }
    if re.search(r"(?i)formal|professional", str(style)):
        templates["ACCEPT"]["hinglish"] = "Haan, yeh theek rahega."
        templates["DECLINE"]["hinglish"] = "Maaf kijiye, is baar nahi ho paayega."
    elif re.search(r"(?i)brief|short|concise", str(style)):
        templates["ACCEPT"]["hinglish"] = "Haan!"
        templates["DECLINE"]["hinglish"] = "Nahi, sorry."
    return templates.get(action, {}).get(language, templates.get(action, {}).get("hinglish"))
