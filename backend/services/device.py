"""Translate untrusted tray observations into existing capture and transition contracts."""
import logging
import os
import time
from collections import Counter
from dataclasses import dataclass
from datetime import timezone
from enum import Enum

from pymongo.errors import PyMongoError
from werkzeug.exceptions import BadRequest, Conflict, HTTPException

from repositories.notification_identity_repository import (
    PACKAGES, account_namespace, package_from_notification_key, tag_reference,
)
from services import automation as auto

logger = logging.getLogger(__name__)
MAX_SNAPSHOT_AGE_MS = 3000
SNAPSHOT_FUTURE_TOLERANCE_MS = max(0, int(os.getenv("DEVICE_SNAPSHOT_FUTURE_TOLERANCE_MS", "1000")))
IDENTITY_FIELDS = ("package_name", "notification_key", "notification_tag", "android_notification_id")
TIMESTAMP_FIELD = "notification_timestamp"


class LiteralFilterOutcome(str, Enum):
    SAFE_LITERAL = "SAFE_LITERAL"
    ESCAPED_LITERAL = "ESCAPED_LITERAL"
    UNSUPPORTED_WILDCARD = "UNSUPPORTED_WILDCARD"
    INVALID_FILTER = "INVALID_FILTER"


@dataclass(frozen=True)
class LiteralFilters:
    outcome: LiteralFilterOutcome
    expressions: tuple[str, str] | None = None


def exact_java_regex(value):
    # Pattern.quote semantics, including a literal quote terminator in the input.
    quoted = value.replace(r"\E", r"\E\\E\Q")
    return r"(?-ix:\A\Q" + quoted + r"\E\z)"


def validate_literal_filters(title, text, *, use_regex=False):
    if any(not isinstance(value, str) or not value.strip() or "\x00" in value for value in (title, text)):
        return LiteralFilters(LiteralFilterOutcome.INVALID_FILTER)
    if use_regex:
        return LiteralFilters(LiteralFilterOutcome.ESCAPED_LITERAL, (exact_java_regex(title), exact_java_regex(text)))
    if any(char in value for value in (title, text) for char in "*?[]\\"):
        # The native Notification Reply action has no verified escape syntax for this setup.
        return LiteralFilters(LiteralFilterOutcome.UNSUPPORTED_WILDCARD)
    return LiteralFilters(LiteralFilterOutcome.SAFE_LITERAL, (title, text))


class AndroidNotificationKey(str):
    """A matched Android key whose final component is a platform UID."""


def plan_target_key(row):
    key = row["key"]
    fields = metadata(row)
    if fields and package_from_notification_key(fields) == fields["package_name"]:
        uid = key.rsplit("|", 1)[1]
        # Only the numeric UID that overlaps the generic PIN rule needs special handling.
        if 5 <= len(uid) <= 8 and uid[0] != "0" and 10000 <= int(uid) % 100000 <= 19999:
            return AndroidNotificationKey(key)
    return key


def plan_requires_redaction(plan, clean, *, stage):
    sanitized = clean(plan)
    fields = [field for field, value in plan.items() if field not in sanitized or sanitized[field] != value]
    if fields:
        logger.warning("Device dispatch rejected stage=%s reason=PLAN_REDACTION_REQUIRED fields=%s", stage, fields)
    return bool(fields)


def tray(body):
    rows = body.get("active_notifications")
    if not isinstance(rows, list) or len(rows) > 250:
        raise BadRequest()
    for row in rows:
        if not isinstance(row, dict) or any(not isinstance(row.get(k), str)
                                           for k in ("packageName", "title", "text")):
            raise BadRequest()
    return rows


def metadata(row):
    if row.get("isGroupSummary") is not False:
        return None
    return notification_fields(row)


def decimal_metadata(value):
    return (isinstance(value, (str, int)) and not isinstance(value, bool) and 1 <= len(str(value)) <= 19
            and str(value).isascii() and str(value).isdigit())


def notification_fields(row):
    if (row["packageName"] not in PACKAGES
            or not all(isinstance(row.get(k), str) and row[k].strip() for k in ("tag", "key"))
            or not all(decimal_metadata(row.get(k)) for k in ("id", "postTime"))):
        return None
    return dict(package_name=row["packageName"], notification_key=row["key"],
                notification_tag=row["tag"], android_notification_id=row["id"],
                notification_timestamp=row["postTime"])


def capture(body):
    trigger = body.get("trigger")
    if not isinstance(trigger, dict):
        raise BadRequest()
    matches = [r for r in tray(body) if r["packageName"] == trigger.get("package_name")
               and r["title"] == trigger.get("title") and r["text"] == trigger.get("text")
               and str(r.get("id")) == str(trigger.get("notification_id"))
               and str(r.get("postTime")) == str(trigger.get("timestamp"))]
    if len(matches) != 1 or not (fields := metadata(matches[0])):
        return None
    for key in ("text_lines", "event_id", "direction", "sender_reference"):
        if key in trigger:
            fields["notification_text_lines" if key == "text_lines" else key] = trigger[key]
    return dict(sender=trigger["title"], message=trigger["text"], is_group_summary=False, **fields)


def evidence(job):
    return dict(match="EXACT", match_count=1, is_group_summary=False,
                package_name=job["device_notification"]["package_name"],
                **{k: job[k] for k in ("capture_id", "recipient_reference",
                                      "notification_title", "notification_text")})


def log_literal_matches(job, total, matches, reason):
    candidates = []
    for row in matches:
        summary = row.get("isGroupSummary")
        tag = row.get("tag")
        reference_matches = False
        if isinstance(tag, str) and tag.strip():
            try:
                reference_matches = (tag_reference(account_namespace(), row["packageName"], tag)
                                     == job.get("recipient_reference"))
            except UnicodeEncodeError:
                pass
        fields = notification_fields(row)
        actions = row.get("actions")
        reply_evidence = reply_action_evidence(row, allow_reply_label=True)
        candidates.append(dict(
            is_group_summary=summary if type(summary) is bool else None,
            has_reply_action=reply_evidence is not None or (isinstance(actions, list) and "Reply" in actions),
            reply_action_evidence=reply_evidence,
            exact_literal_match=(row["title"] == job["notification_title"]
                                 and row["text"] == job["notification_text"]),
            recipient_reference_matches=reference_matches,
            notification_metadata_matches=fields is not None and fields == job.get("device_notification"),
        ))
    logger.warning("Device dispatch literal scan reason=%s notifications_received=%d literal_matches=%d candidates=%s",
                   reason, total, len(matches), candidates)


def content_differences(job, row):
    return [field for field, key in (("notification_title", "title"), ("notification_text", "text"))
            if job[field] != row[key]]


def has_newer_content(job, row, approved):
    observed = metadata(row)
    return (row["title"] == job["notification_title"] and row["text"] != job["notification_text"]
            and observed and not identity_differences(approved, observed)
            and tag_reference(account_namespace(), row["packageName"], row["tag"]) == job.get("recipient_reference")
            and decimal_metadata(approved.get(TIMESTAMP_FIELD))
            and int(observed[TIMESTAMP_FIELD]) > int(approved[TIMESTAMP_FIELD]))


def match_target(job, rows, *, allow_summary_collisions=False):
    title, text = job.get("notification_title"), job.get("notification_text")
    if any(not isinstance(value, str) or not value.strip() for value in (title, text)):
        return None, "INVALID_TARGET_TEXT"
    # Fold only for collision detection. The selected strings must match exactly.
    matches = [r for r in rows if r["packageName"] == "com.whatsapp"
               and r["title"].strip().casefold() == title.strip().casefold()
               and r["text"].strip().casefold() == text.strip().casefold()]
    candidates = matches
    if allow_summary_collisions and len(matches) > 1:
        # An explicit empty action list establishes absence of a Reply action.
        # Keep unknown classifications, missing actions and any nonempty action list.
        candidates = [r for r in matches if not (r.get("isGroupSummary") is True and r.get("actions") == [])]
    if matches and len(candidates) != 1:
        log_literal_matches(job, len(rows), matches, "AMBIGUOUS_LITERAL_MATCH")
        return None, "AMBIGUOUS_LITERAL_MATCH"
    approved = job.get("device_notification") or {}
    slot_rows = [r for r in rows if r["packageName"] == approved.get("package_name")
                 and r.get("key") == approved.get("notification_key")]
    if len(slot_rows) > 1:
        return None, "AMBIGUOUS_NOTIFICATION_IDENTITY"
    if slot_rows and has_newer_content(job, slot_rows[0], approved):
        log_target_fields("TARGET_CONTENT_CHANGED", ["notification_text"])
        return None, "TARGET_CONTENT_CHANGED"
    if not candidates:
        log_literal_matches(job, len(rows), matches, "NO_LITERAL_MATCH")
        return None, "NO_LITERAL_MATCH"
    row = candidates[0]
    fields = metadata(row)
    if row["title"] != title or row["text"] != text:
        log_target_fields("LITERAL_MISMATCH", content_differences(job, row))
        return None, "LITERAL_MISMATCH"
    if not fields:
        return None, "INVALID_TARGET_METADATA"
    changed = identity_differences(approved, fields)
    if changed:
        log_target_fields("CHANGED_TARGET_METADATA", changed)
        return None, "CHANGED_TARGET_METADATA"
    ref = tag_reference(account_namespace(), row["packageName"], row["tag"])
    if ref != job.get("recipient_reference"):
        log_target_fields("RECIPIENT_MISMATCH", ["recipient_reference"])
        return None, "RECIPIENT_MISMATCH"
    if not decimal_metadata(approved.get(TIMESTAMP_FIELD)):
        log_target_fields("INVALID_APPROVED_METADATA", [TIMESTAMP_FIELD])
        return None, "INVALID_APPROVED_METADATA"
    if int(fields[TIMESTAMP_FIELD]) < int(approved[TIMESTAMP_FIELD]):
        log_target_fields("OLDER_NOTIFICATION_VERSION", [TIMESTAMP_FIELD])
        return None, "OLDER_NOTIFICATION_VERSION"
    if fields[TIMESTAMP_FIELD] != approved[TIMESTAMP_FIELD]:
        logger.info("Device dispatch accepted metadata refresh fields=%s", [TIMESTAMP_FIELD])
    return row, None


def identity_differences(approved, observed):
    return [field for field in IDENTITY_FIELDS
            if (str(approved.get(field)) != str(observed[field]) if field == "android_notification_id"
                else approved.get(field) != observed[field])]


def log_target_fields(reason, fields):
    logger.warning("Device dispatch target rejected reason=%s fields=%s", reason, fields)


def invalid_binding_fields(job):
    approved = job.get("device_notification") or {}
    invalid = [field for field in ("notification_title", "notification_text")
               if not isinstance(job.get(field), str) or not job[field].strip()]
    invalid.extend(field for field in ("notification_key", "notification_tag")
                   if not isinstance(approved.get(field), str) or not approved[field].strip())
    invalid.extend(field for field in ("android_notification_id", TIMESTAMP_FIELD)
                   if not decimal_metadata(approved.get(field)))
    if approved.get("package_name") != "com.whatsapp":
        invalid.append("package_name")
    return invalid


def live_target_evidence(row, *, allow_reply_label=False):
    actions = row.get("actions")
    if not isinstance(actions, list) or not actions:
        return None, "MISSING_ACTION_METADATA"
    evidence = reply_action_evidence(row, allow_reply_label=allow_reply_label)
    return (evidence, None) if evidence else (None, "NO_FREE_FORM_REPLY_ACTION")


def reply_action_evidence(row, *, allow_reply_label):
    actions = row.get("actions")
    if not isinstance(actions, list):
        return None
    for action in actions:
        if (isinstance(action, dict) and type(action.get("semanticAction")) is int
                and action["semanticAction"] == 1 and isinstance(action.get("remoteInputs"), list)
                and any(isinstance(item, dict) and item.get("allowFreeFormInput") is True
                        for item in action["remoteInputs"])):
            return "VERIFIED_FREE_FORM"
    # The observed MacroDroid format is a list of labels. A label is only
    # compatibility evidence. Mixed or malformed metadata cannot use it.
    if (allow_reply_label and all(isinstance(action, str) and action.strip() for action in actions)
            and actions.count("Reply") == 1):
        return "MACRODROID_REPLY_LABEL"
    return None


def record_failure(operation, reason, age_ms, stage):
    logger.warning("Device %s rejected stage=%s reason=%s age_ms=%s", operation, stage, reason, age_ms)
    try:
        auto.db.device_diagnostics.update_one({"_id": operation}, {"$set": {
            "reason": reason, "age_ms": age_ms, "stage": stage, "at": auto.now(),
        }}, upsert=True)
    except (PyMongoError, OverflowError):
        logger.warning("Device diagnostic storage unavailable")


def fresh(stamp, *, stage="queue"):
    age_ms = time.time_ns() // 1_000_000 - stamp
    if -SNAPSHOT_FUTURE_TOLERANCE_MS <= age_ms <= MAX_SNAPSHOT_AGE_MS:
        return True
    record_failure("dispatch", "STALE_SNAPSHOT", age_ms, stage)
    return False


def stopped(reason, simulation, dispatch_id="", claim_id=""):
    return dict(success=True, execute=False, simulation=simulation, reason=reason,
                dispatch_id=dispatch_id, claim_id=claim_id)


def transition(stage, job, data, *, claim, server_exact_regex=False):
    try:
        result = auto.transition(job["dispatch_id"], data, claim=claim, server_exact_regex=server_exact_regex)
    except HTTPException as exc:
        logger.warning("Device dispatch rejected stage=%s simulation=%s reason=%s status=%s",
                       stage, job["simulation"], getattr(exc, "diagnostic_code", "TRANSITION_REJECTED"), exc.code)
        raise
    except PyMongoError:
        logger.warning("Device dispatch rejected stage=%s simulation=%s reason=STORAGE_ERROR",
                       stage, job["simulation"])
        raise
    if stage == "claim" and result["delivery_status"] != "CLAIMED":
        logger.warning("Device dispatch rejected stage=claim simulation=%s reason=%s",
                       job["simulation"], result.get("failure_reason", "CLAIM_BLOCKED"))
    return result


def dispatch(body, clean):
    try:
        rows = tray(body)
    except BadRequest:
        logger.warning("Device dispatch rejected stage=request reason=INVALID_SNAPSHOT")
        raise
    stamp = body.get("snapshot_at_ms")
    if type(stamp) is not int or type(body.get("live")) is not bool:
        logger.warning("Device dispatch rejected stage=request reason=INVALID_TIMESTAMP_OR_MODE")
        raise BadRequest()
    auto.sweep()
    simulation = not body["live"]
    use_regex = not simulation and os.getenv("ENABLE_MACRODROID_TITLE_TEXT_REGEX") == "true"
    allow_summary_collisions = not simulation and os.getenv("ENABLE_MACRODROID_SUMMARY_COLLISION") == "true"
    query = dict(delivery_status="QUEUED", approval_source="HUMAN", simulation=simulation)
    rejections = Counter()

    def log_rejections():
        if rejections:
            logger.warning("Device dispatch candidates rejected simulation=%s reasons=%s",
                           simulation, dict(rejections))

    for job in auto.drafts.find(query).sort("_id", 1):
        if not fresh(stamp):
            log_rejections()
            return stopped("STALE_SNAPSHOT", simulation)
        invalid = invalid_binding_fields(job)
        if invalid:
            log_target_fields("INVALID_APPROVED_METADATA", invalid)
            auto.cancel_queued_device_draft(job, "INVALID_APPROVED_METADATA", fields=invalid)
            rejections["INVALID_APPROVED_METADATA"] += 1
            continue
        source, reasons = auto.approved_capture_reasons(job, "com.whatsapp")
        if reasons:
            reason = reasons[0]["code"]
            auto.cancel_queued_device_draft(job, reason)
            rejections[reason] += 1
            continue
        if source.get("device_notification") != job["device_notification"]:
            changed = [field for field in (*IDENTITY_FIELDS, TIMESTAMP_FIELD)
                       if (source.get("device_notification") or {}).get(field) != job["device_notification"][field]]
            log_target_fields("SOURCE_CAPTURE_MISMATCH", changed)
            auto.cancel_queued_device_draft(job, "SOURCE_CAPTURE_MISMATCH", fields=changed)
            rejections["SOURCE_CAPTURE_MISMATCH"] += 1
            continue
        rejection = auto.device_offer_rejection(job)
        if rejection:
            if rejection in {"DRAFT_SUPERSEDED", "LEGACY_RECIPIENT_REFERENCE"}:
                auto.cancel_queued_device_draft(job, rejection)
            rejections[rejection] += 1
            continue
        row, rejection = match_target(job, rows, allow_summary_collisions=allow_summary_collisions)
        if rejection:
            if rejection == "TARGET_CONTENT_CHANGED" and fresh(stamp, stage="supersession"):
                # Tray observations cannot establish which changes came from an
                # incoming message. The capture webhook owns inbox ingestion.
                auto.cancel_queued_device_draft(job, rejection)
            rejections[rejection] += 1
            continue
        key = job["dispatch_id"]
        data = dict(evidence(job), observed_recipient_reference=job["recipient_reference"])
        if not simulation:
            filters = validate_literal_filters(row["title"], row["text"], use_regex=use_regex)
            if filters.expressions is None:
                logger.warning("Device dispatch rejected stage=plan reason=UNSAFE_LITERAL_FILTER outcome=%s",
                               filters.outcome.value)
                rejections["UNSAFE_LITERAL_FILTER"] += 1
                continue
            target_title, target_text = filters.expressions
            reply_evidence, rejection = live_target_evidence(
                row, allow_reply_label=os.getenv("ENABLE_MACRODROID_TITLE_TEXT_REPLY_LABEL") == "true")
            if rejection:
                rejections[rejection] += 1
                continue
            data.update(notification_target_mode="TITLE_TEXT", notification_target_bound=False,
                        notification_filters_literal=True, notification_filter_match_count=1)
            plan = dict(dispatch_id=key, simulation=False, target_title=row["title"], target_text=row["text"],
                        target_package=row["packageName"], target_key=plan_target_key(row), reply=job["approved_reply"])
            if plan_requires_redaction(plan, clean, stage="plan"):
                rejections["PLAN_REDACTION_REQUIRED"] += 1
                continue
            if use_regex:
                plan.update(target_title=target_title, target_text=target_text)
                if plan_requires_redaction(plan, clean, stage="regex_plan"):
                    rejections["PLAN_REDACTION_REQUIRED"] += 1
                    continue
        log_rejections()
        claimed = transition("claim", job, data, claim=True, server_exact_regex=use_regex)
        if claimed["delivery_status"] != "CLAIMED":
            return stopped("BLOCKED", simulation)
        if simulation:
            return stopped("SIMULATED", simulation, key, claimed["claim_id"])
        plan["claim_id"] = claimed["claim_id"]
        if not fresh(stamp, stage="authorization"):
            return stopped("RECHECK_FAILED", simulation)
        if claimed["approved_reply"] != plan["reply"]:
            logger.warning("Device dispatch rejected stage=authorization reason=CLAIM_REPLY_CHANGED")
            return stopped("RECHECK_FAILED", simulation)
        authorized = transition("authorization", claimed, dict(data, claim_id=claimed["claim_id"]), claim=True,
                                server_exact_regex=use_regex)
        deadline = authorized["reply_authorization_until"].replace(tzinfo=timezone.utc)
        if not fresh(stamp, stage="release"):
            return stopped("RECHECK_FAILED", simulation)
        if deadline <= auto.now():
            rejection = "AUTHORIZATION_DEADLINE_ELAPSED"
        elif authorized["approved_reply"] != plan["reply"]:
            rejection = "AUTHORIZED_REPLY_CHANGED"
        elif plan_requires_redaction(plan, clean, stage="release"):
            rejection = "PLAN_REDACTION_REQUIRED"
        else:
            if reply_evidence == "MACRODROID_REPLY_LABEL":
                logger.warning("Device dispatch released human-approved TITLE_TEXT with Reply label evidence")
            return dict(success=True, execute=True, **plan, authorization_until_ms=int(deadline.timestamp()*1000))
        logger.warning("Device dispatch rejected stage=release reason=%s", rejection)
        return stopped("RECHECK_FAILED", simulation)
    if rejections:
        log_rejections()
        return stopped("NO_SAFE_TARGET", simulation)
    logger.debug("Device dispatch stage=queue simulation=%s reason=NO_PENDING_DISPATCH", simulation)
    return stopped("NO_PENDING_DISPATCH", simulation)


def acknowledge(body):
    if any(not isinstance(body.get(k), str) or not body[k] for k in ("dispatch_id", "claim_id", "result")):
        logger.warning("Device dispatch rejected stage=ack reason=INVALID_ACK_FIELDS")
        raise BadRequest()
    job = auto.drafts.find_one({"dispatch_id": body["dispatch_id"], "claim_id": body["claim_id"]})
    if not job or not (job.get("device_notification") or {}).get("package_name"):
        logger.warning("Device dispatch rejected stage=ack reason=CLAIM_OR_CAPTURE_UNAVAILABLE")
        raise Conflict()
    result = transition("ack", job, dict(evidence(job), claim_id=body["claim_id"],
                                         result=body["result"]), claim=False)
    return dict(success=True, delivery_status=result["delivery_status"])
