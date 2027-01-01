"""Shared API boundary and resource handlers for the local, single-owner backend."""
import hmac
import secrets
import time
from threading import Lock
import os
import re
from datetime import datetime, timezone

from bson import ObjectId
from flask import Blueprint, jsonify, request
from flask.json.provider import DefaultJSONProvider
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError
from werkzeug.exceptions import BadRequest, Conflict, HTTPException, NotFound

from config.database import database as db, check_database_connection
from intelligence.retrieval.context_builder import redact
from preprocessing.historical_importer import preview_chat, commit_preview
from repositories.assistant_repository import get_session
from services import automation as auto
from services.device import AndroidNotificationKey
from services.reminders import tick

api = Blueprint("resources", __name__)


def clean(value):
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(auto.IST).isoformat()
    if isinstance(value, dict):
        # Android notification identity is opaque platform metadata. Device
        # claim verification requires byte-for-byte values, so preserve this
        # nested object; it is only projected by authenticated device routes.
        return {k: (v if k == "device_notification" else clean(v)) for k, v in value.items()
                if k not in {"event_id", "claim_id_internal", "import_fingerprint", "key", "origin"}}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, str):
        android_key = isinstance(value, AndroidNotificationKey)
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return value
        for key in ("WEBHOOK_TOKEN", "USER_API_TOKEN", "DEVICE_TOKEN"):
            secret = os.getenv(key)
            if secret:
                value = value.replace(secret, "[REDACTED]")
        if re.search(r"(?i)\b(otp|pin|password|credential|passcode|verification code|bearer|token|api.key|passwd)\b", value):
            return "[REDACTED]"
        value = re.sub(r"(?i)(?:sk-|ghp_|eyJ)[A-Za-z0-9_.-]{12,}", "[REDACTED]", value)
        if re.fullmatch(r"\d{4,8}", value) or ("|com.whatsapp|" in value and not android_key
                                                  and re.search(r"\|\d{4,8}$", value)):
            return "[REDACTED]"
        if android_key:
            prefix, separator, uid = value.rpartition("|")
            if uid.isdecimal():
                return redact(prefix) + separator + uid
        if re.fullmatch(r"[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}", value):
            return value
        return redact(value)
    return value


class PrivateJSON(DefaultJSONProvider):
    def response(self, *args, **kwargs):
        return super().response(*(clean(arg) for arg in args), **clean(kwargs))


sessions = {}
session_lock = Lock()


@api.route("/api/session", methods=["GET", "POST", "DELETE"])
def browser_session():
    response = jsonify(success=True)
    with session_lock:
        if request.method != "GET":
            sessions.pop(request.cookies.get("desk"), None)
            if request.method == "DELETE":
                response.delete_cookie("desk", path="/api")
        if request.method == "POST":
            sid = secrets.token_urlsafe(32)
            if len(sessions) >= 32:
                sessions.pop(next(iter(sessions)))
            sessions[sid] = (time.monotonic() + 28800, os.getenv("USER_API_TOKEN"))
            response.set_cookie("desk", sid, httponly=True, samesite="Strict",
                                secure=request.is_secure, path="/api", max_age=28800)
    return response


def authenticated():
    device = request.path == "/api/notification" or request.path.startswith("/api/device/")
    user = os.getenv("USER_API_TOKEN", "")
    android = os.getenv("DEVICE_TOKEN") or os.getenv("WEBHOOK_TOKEN", "")
    if user and user in (android, os.getenv("WEBHOOK_TOKEN", "")):
        return False
    if not device and user and "Authorization" not in request.headers:
        if request.path == "/api/session" and request.method == "POST":
            return False  # A new owner session requires the bearer token.
        with session_lock:
            expires, owner = sessions.get(request.cookies.get("desk"), (0, None))
        return (request.headers.get("X-Agent-Desk") == "1" and
                expires > time.monotonic() and owner == user)
    expected = android if device else user
    supplied = request.headers.get("X-Webhook-Token" if device else "Authorization", "")
    return bool(expected) and hmac.compare_digest(
        supplied.encode(), (expected if device else "Bearer " + expected).encode())


def install(app):
    app.json = PrivateJSON(app)
    app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 * 1024
    app.register_blueprint(api)

    @app.before_request
    def guard():
        origin = request.headers.get("Origin")
        if origin and origin != os.getenv("FRONTEND_ORIGIN", "http://127.0.0.1:5176"):
            return jsonify(success=False, error="Origin denied"), 403
        if request.path != "/health" and not authenticated():
            if request.path == "/api/session" and request.method=="POST":
                from services.reminders import alert
                alert("login:"+str(int(time.time()//300)), "Failed owner sign-in")
            return jsonify(success=False, error="Unauthorized"), 401
        if request.path == "/api/import" and request.mimetype == "multipart/form-data":
            return
        if (request.method in ("POST", "PATCH") and request.path != "/api/notification"
                and not isinstance(request.get_json(silent=True), dict)):
            raise BadRequest()

    @app.errorhandler(Exception)
    def error(exc):
        status = 500
        if isinstance(exc, HTTPException):
            status = exc.code
        elif isinstance(exc, DuplicateKeyError):
            status = 409
        elif isinstance(exc, PyMongoError):
            status = 503
        elif isinstance(exc, ValueError):
            status = 400
        if isinstance(exc, Conflict) and exc.description != Conflict.description:
            return jsonify(success=False, error=exc.description), status
        return jsonify(success=False, error={400: "Invalid request", 404: "Not found",
                       409: "Conflict", 413: "Too large", 503: "Unavailable"}.get(status, "Request failed")), status

    @app.after_request
    def private(response):
        response.headers["Cache-Control"] = "no-store"
        operation = {"/api/device/dispatch": "dispatch", "/api/device/ack": "ack"}.get(request.path)
        if operation and response.status_code >= 400:
            reason = {400: "INVALID_REQUEST", 401: "UNAUTHORIZED", 403: "ORIGIN_DENIED",
                      404: "NOT_FOUND", 409: "CONFLICT", 413: "REQUEST_TOO_LARGE",
                      503: "DEPENDENCY_UNAVAILABLE"}.get(response.status_code, "HTTP_ERROR")
            app.logger.warning("Device request rejected operation=%s reason=%s status=%d",
                               operation, reason, response.status_code)
        return response


def oid(value):
    if not isinstance(value, str) or not ObjectId.is_valid(value):
        raise BadRequest()
    return ObjectId(value)


def required(value):
    if value is None:
        raise NotFound()
    return value


def string(value, limit=500):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise BadRequest()
    return value.strip()


def opaque(value):
    value = string(value, 128)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value) or clean(value) != value:
        raise BadRequest()
    return value


def page(collection, query=None, projection=None):
    limit = int(request.args.get("limit", 30))
    if not 1 <= limit <= 100:
        raise BadRequest()
    filters = dict(query or {})
    if "before" in request.args:
        filters["_id"] = {"$lt": oid(request.args["before"])}
    rows = list(collection.find(filters, projection).sort("_id", -1).limit(limit + 1))
    cursor = rows[limit - 1]["_id"] if len(rows) > limit else None
    return jsonify(success=True, items=rows[:limit], next_cursor=cursor)


@api.get("/health")
def health():
    check_database_connection()
    return jsonify(success=True, database="ready", simulation=True)


def dashboard_batches():
    rows = list(db.conversation_buffers.find(
        {"status": {"$in": ["ACTIVE", "READY", "FLUSHING"]}}).sort("first_message_at", 1).limit(12))
    rows += list(db.analysis_batches.find().sort("created_at", -1).limit(8))
    result = []
    for row in rows:
        ids = row.get("flushing_message_ids") or row.get("message_ids")
        if not ids:
            continue
        cid = row["conversation_id"]
        contact = db.conversations.find_one({"_id": cid}, {"display_name": 1}) or {}
        messages = list(db.messages.find({"conversation_id": cid, "_id": {"$in": ids}},
                        {"content": 1, "sender_name": 1, "received_at": 1, "notification_at": 1, "routing": 1}))
        if not messages:
            continue
        messages.sort(key=lambda m: (m.get("notification_at", m["received_at"]), m["received_at"], m["_id"]))
        draft = db.reply_drafts.find_one({"batch_id": row["batch_id"]}) if row.get("batch_id") else None
        review_fields = {}
        if row["status"] == "MANUAL_REVIEW" and not draft:
            analysis = db.message_analysis.find_one(
                {"batch_id": row["batch_id"], "conversation_id": cid},
                {"review_reason": 1, "decision_reason": 1, "message_id": 1}) or {}
            source_id = analysis.get("message_id") or messages[-1]["_id"]
            source = next((m for m in messages if m["_id"] == source_id), messages[-1])
            code = (source.get("routing") or {}).get("validation_rejection_reason") or row.get("review_code")
            review_fields = dict(review_reason=analysis.get("review_reason") or analysis.get("decision_reason")
                                 or row.get("review_reason") or "No detailed review reason was recorded",
                                 review_code=code, review_source_id=source["_id"])
        elif row["status"] == "FAILED":
            review_fields = dict(review_reason="Reply processing failed after retries",
                                 review_code=row.get("error"), review_source_id=messages[-1]["_id"])
        result.append(dict(_id=row["_id"], name=contact.get("display_name") or messages[0].get("sender_name"),
                           status=row["status"], deadline=row.get("process_after"),
                           messages=[m["content"] for m in messages], reply=(draft or {}).get("generated_reply"),
                           draft_approval_status=(draft or {}).get("approval_status"), **review_fields))
    return result


@api.get("/api/dashboard")
def dashboard():
    tick()
    from datetime import timedelta
    auto.drafts.update_many({"approval_status":"PENDING_APPROVAL","created_at":{"$lte":auto.now()-timedelta(hours=24)}},{"$set":{"approval_status":"EXPIRED"}})
    today = auto.now().astimezone(auto.IST).replace(hour=0, minute=0, second=0, microsecond=0)
    unanswered = list(db.messages.aggregate([
        {"$match":{"source":{"$ne":"whatsapp_export"},"direction":{"$ne":"outgoing"},"dismissed":{"$ne":True}}},
        {"$sort":{"received_at":-1}},
        {"$lookup":{"from":"message_analysis","localField":"_id","foreignField":"incoming_ids","as":"decisions"}},
        {"$match":{"decisions.decision":{"$ne":"NO_REPLY_REQUIRED"}}},
        {"$limit":6},{"$project":{"sender_name":1,"content":1,"conversation_id":1,"received_at":1}}]))
    from config.buffer_settings import ENABLE_STAGE2_ATTENTION
    attention = list(db.attention_items.find({"status": {"$in": ["OPEN", "ACKNOWLEDGED"]}})
                     .sort([("severity", -1), ("updated_at", -1)]).limit(5)) if ENABLE_STAGE2_ATTENTION else []
    attention_open = db.attention_items.count_documents({"status": "OPEN"}) if ENABLE_STAGE2_ATTENTION else 0
    diagnostics = {row.pop("_id"): row for row in db.device_diagnostics.find(
        {"_id": {"$in": ["capture", "dispatch"]}}, {"reason": 1, "stage": 1, "age_ms": 1, "at": 1})}
    return jsonify(success=True, attention_enabled=ENABLE_STAGE2_ATTENTION, device_diagnostics=diagnostics,
                   attention=attention, attention_open=attention_open, message_batches=dashboard_batches(),
                   security=db.alerts.count_documents({"category":"SECURITY","status":{"$in":["OPEN","ACKNOWLEDGED"]}}),
                   security_active=db.alerts.count_documents({"category":"SECURITY","status":"OPEN","severity":"HIGH"}),
                   alert_categories=list(db.alerts.aggregate([{"$match":{"status":"OPEN"}},{"$group":{"_id":"$category","count":{"$sum":1}}}])),
                   unanswered=unanswered, today=db.messages.count_documents({"received_at":{"$gte":today},"direction":{"$ne":"outgoing"}}),
                   replies=db.reply_drafts.count_documents({"delivery_status":"SIMULATED"}),
                   important=db.message_analysis.count_documents({"analysis.priority":"HIGH"}),
                   pending_jobs=db.analysis_jobs.count_documents({"status":"pending"})+db.analysis_batches.count_documents({"status":"PENDING"}),
                   processing=db.analysis_jobs.count_documents({"status":"processing"})+db.analysis_batches.count_documents({"status":"PROCESSING"}),
                   approvals=list(auto.drafts.find({"approval_status":"PENDING_APPROVAL"},{"generated_reply":1,"approval_status":1,"created_at":1,"version":1,"personalization":1,"source_message_ids":1,"incoming_ids":1}).sort("_id",-1).limit(4)),
                   recent=list(auto.drafts.find({"dispatch_id":{"$exists":True}},{"delivery_status":1,"generated_reply":1,"updated_at":1}).sort("updated_at",-1).limit(4)),
                   activity=list(db.message_analysis.find({},{"decision":1,"decision_reason":1,"created_at":1}).sort("_id",-1).limit(4)),
                   conversations=db.conversations.count_documents({}),
                   messages=db.messages.count_documents({}), alerts=db.alerts.count_documents({"read": False}),
                   pending_tasks=db.tasks.count_documents({"status": "PENDING"}),
                   pending_drafts=db.reply_drafts.count_documents({"approval_status": "PENDING_APPROVAL"}),
                   recent_contacts=list(db.messages.aggregate([
                       {"$match": {"direction": {"$ne": "outgoing"}, "sender_name": {"$exists": True}}},
                       {"$sort": {"received_at": -1}},
                       {"$group": {"_id": "$conversation_id", "name": {"$first": "$sender_name"},
                                   "last_message": {"$first": "$content"}, "last_at": {"$first": "$received_at"},
                                   "message_count": {"$sum": 1}}},
                       {"$sort": {"last_at": -1}}, {"$limit": 6}
                   ])))


@api.get("/api/messages/incoming")
def incoming_messages():
    # Older notification records predate record_kind and device identifiers.
    query = {"record_kind": {"$in": ["notification_message", None]},
             "source": {"$ne": "whatsapp_export"}, "direction": {"$ne": "outgoing"},
             "$or": [{"record_kind": "notification_message"}, {"notification_count": {"$exists": True}}]}
    return page(db.messages, query,
                {"conversation_id": 1, "sender_name": 1, "content": 1,
                 "message_type": 1, "received_at": 1, "conversation_type": 1})


@api.get("/api/conversations")
def conversations():
    q = re.escape(request.args.get("q","")[:100])
    query = {"$or": [{field: {"$regex": q, "$options": "i"}}
                     for field in ("conversation_name", "display_name")]} if q else {}
    if request.args.get("contacts_only") == "1":
        query.update(conversation_type="PERSONAL", conversation_name={"$regex": "^ref:"})
    elif request.args.get("personal_only") == "1":
        query["conversation_type"] = "PERSONAL"
    elif request.args.get("include_contacts") != "1":
        query["identity_only"] = {"$ne": True}
    return page(db.conversations, query)


@api.post("/api/settings/instruction")
def instruction():
    action = request.json.get("action")
    ids = request.json.get("ids", [])
    if action == "selected":
        if not isinstance(ids,list) or not 1 <= len(ids) <= 100:
            raise BadRequest()
        ids = [oid(v) for v in ids]
        if db.conversations.count_documents({"_id":{"$in":ids},"conversation_type":"PERSONAL"}) != len(ids):
            raise BadRequest()
    elif action not in ("clear","today") or ids:
        raise BadRequest()
    return jsonify(success=True, settings=auto.restrict(ids, action=="clear"))


@api.post("/api/messages/<mid>/dismiss")
def dismiss(mid):
    required(db.messages.find_one_and_update({"_id":oid(mid)},{"$set":{"dismissed":True}}))
    return jsonify(success=True)


@api.get("/api/conversations/<cid>/messages")
def messages(cid):
    if request.args.get("order") != "timeline":
        return page(db.messages, {"conversation_id": oid(cid)}, {"notification_id": 0, "recipient_reference": 0})
    query = {"conversation_id":oid(cid)}
    if request.args.get("before"):
        pivot = required(db.messages.find_one({**query,"_id":oid(request.args["before"])}))
        query["$or"] = [{"received_at":{"$lt":pivot["received_at"]}},
                        {"received_at":pivot["received_at"],"_id":{"$lt":pivot["_id"]}}]
    rows = list(db.messages.find(query,{"notification_id":0,"recipient_reference":0}).sort([("received_at",-1),("_id",-1)]).limit(31))
    return jsonify(success=True,items=rows[:30][::-1],next_cursor=rows[29]["_id"] if len(rows)>30 else None)


@api.get("/api/messages/<mid>/analysis")
def analysis(mid):
    return jsonify(success=True, analysis=required(db.message_analysis.find_one(
        {"$or": [{"message_id": oid(mid)}, {"incoming_ids": oid(mid)}]})))


@api.get("/api/agent/activity")
def activity():
    return page(db.message_analysis)


@api.get("/api/assistant/sessions/<sid>")
def session(sid):
    return jsonify(success=True, session=required(get_session(opaque(sid))))


@api.post("/api/import")
def historical():
    multipart = request.mimetype == "multipart/form-data"
    if multipart:
        data = request.form.to_dict()
        upload = request.files["file"]
        data.update(text=upload.read().decode("utf-8-sig"),source=upload.filename,confirmed=data.get("confirmed")=="true")
    else:
        data = request.json
    owner = string(data.get("owner"))
    date_format = data.get("date_format", "day_first")
    if date_format not in ("day_first", "month_first"):
        raise BadRequest()
    string(data.get("text"), 3000000)
    preview = preview_chat(data["text"], [owner], date_format)
    target = None
    if multipart and preview["message_count"]>10000:
        raise BadRequest()
    if multipart:
        from intelligence.decision_engine import is_sensitive
        from preprocessing.historical_importer import _fingerprint, HEADER, _parse_datetime
        from itertools import takewhile
        from zoneinfo import ZoneInfo
        kind = data.get("type","PERSONAL")
        name = string(data.get("name"))
        if kind not in ("PERSONAL","GROUP") or name.startswith(("ref:","unbound:")):
            raise BadRequest()
        if data.get("cid"):
            target = required(db.conversations.find_one({"_id":oid(data["cid"]),"conversation_type":kind}))
            if not data.get("verified") == "true":
                raise BadRequest()
        else:
            target = db.conversations.find_one({"conversation_type":kind,"conversation_name":name})
        seen = set()
        kept = []
        for m in preview["messages"]:
            if is_sensitive(m["content"]) or clean(m["content"]) != m["content"]:
                continue
            m["received_at"] = m["received_at"].replace(tzinfo=ZoneInfo("Asia/Kolkata")).astimezone(timezone.utc)
            seen.add(_fingerprint(target["_id"] if target else None,m,upload.filename))
            kept.append(m)
        report = preview["cleaning_report"]
        report["sensitive"] = preview["message_count"]-len(kept)
        report["duplicates"] = len(kept)-len(seen)+db.messages.count_documents({"import_fingerprint":{"$in":list(seen)}})
        report["unparsed_prefix_lines"] = sum(1 for _ in takewhile(lambda line: not HEADER.match(line),data["text"].splitlines()))
        report["parsing_failures"] = report["unparsed_prefix_lines"] + sum(1 for line in data["text"].splitlines()[report["unparsed_prefix_lines"]:] if (match := HEADER.match(line)) and not _parse_datetime(match[1],match[2],date_format))
        preview.update(messages=kept,message_count=len(kept))
    summary = dict(total=preview["message_count"], cleaning_report=preview["cleaning_report"],
                   outgoing=sum(m["direction"] == "outgoing" for m in preview["messages"]))
    summary.update(incoming=summary["total"]-summary["outgoing"],senders=preview["senders"][:50])
    if len(preview["messages"]) > 10000:
        raise BadRequest()
    if data.get("confirmed") is True:
        if db.vector_jobs.count_documents({"status": "pending"}) + summary["total"] > 10000:
            return jsonify(success=False, error="Queue full"), 429
        kind = data.get("type", "PERSONAL")
        name = string(data.get("name"))
        if kind not in ("PERSONAL", "GROUP") or name.startswith(("ref:", "unbound:")) or not summary["outgoing"]:
            raise BadRequest()
        summary.update(commit_preview(preview, kind, name, string(data.get("source")), confirmed=True, target_id=target["_id"] if target else None))
    return jsonify(success=True, **summary)


@api.route("/api/settings", methods=["GET", "PATCH"])
def settings():
    values = auto.configure(request.json) if request.method == "PATCH" else auto.settings()
    return jsonify(success=True, settings={**values, "dispatch_mode": auto.dispatch_mode(values)})


@api.get("/api/owner-profile/preferences")
def owner_preferences():
    from repositories.owner_profile_repository import get_owner_profile
    return jsonify(success=True, preferences=get_owner_profile().get("preferences", []))


@api.post("/api/owner-profile/preferences")
@api.patch("/api/owner-profile/preferences/<preference_id>")
def change_owner_preference(preference_id=None):
    from repositories.owner_profile_repository import get_owner_profile, save_preference
    data = request.json
    if data.keys() - {"value", "status", "source", "confidence", "expires_at", "category"} or "value" not in data:
        raise BadRequest()
    if request.method == "POST" and data.get("status", "CONFIRMED") != "CONFIRMED":
        raise BadRequest()
    previous = next((item for item in get_owner_profile().get("preferences", [])
                     if item.get("id") == preference_id), {})
    if preference_id and not previous:
        raise NotFound()
    expiry = data.get("expires_at", previous.get("expires_at"))
    if expiry and "expires_at" in data:
        expiry = datetime.fromisoformat(string(expiry))
        if not expiry.tzinfo:
            raise BadRequest()
        expiry = expiry.astimezone(timezone.utc)
    with auto.lock:
        if previous:
            db.contact_profiles.update_many({"shared_fact_ids": preference_id},
                                            {"$pull": {"shared_fact_ids": preference_id}})
        item = save_preference(data["value"], status=data.get("status", previous.get("status", "CONFIRMED")),
            source=data.get("source", "owner_edit"), confidence=data.get("confidence", 1.0),
            expires_at=expiry, preference_id=preference_id, category=data.get("category", previous.get("category", "general")))
    return jsonify(success=True, preference=item)


@api.delete("/api/owner-profile/preferences/<preference_id>")
def remove_owner_preference(preference_id):
    from repositories.owner_profile_repository import delete_preference
    with auto.lock:
        if not delete_preference(preference_id):
            raise NotFound()
        db.contact_profiles.update_many({"shared_fact_ids": preference_id}, {"$pull": {"shared_fact_ids": preference_id}})
    return jsonify(success=True)


@api.get("/api/owner-profile/instructions")
def owner_instructions():
    from intelligence.instruction_service import list_instructions
    return jsonify(success=True, instructions=list_instructions())


@api.post("/api/owner-profile/instructions/extract")
def extract_owner_instruction():
    from intelligence.instruction_service import create_instruction, extract_instruction
    data = request.json
    if data.keys() != {"text"}:
        raise BadRequest()
    extracted = extract_instruction(string(data["text"], 1000))
    if extracted["status"] == "READY":
        return jsonify(success=True, **extracted,
                       stored=create_instruction(extracted["instruction"]))
    return jsonify(success=True, **extracted)


@api.post("/api/owner-profile/instructions")
def create_owner_instruction():
    from intelligence.instruction_service import create_instruction
    data = request.json
    allowed = {"action", "activity", "contact_name", "start_date", "end_date", "original_text", "is_exception", "owner_confirmed"}
    if data.keys() - allowed or data.get("owner_confirmed", True) is not True:
        raise BadRequest()
    return jsonify(success=True, instruction=create_instruction(data)), 201


@api.patch("/api/owner-profile/instructions/<instruction_id>")
def revise_owner_instruction(instruction_id):
    from intelligence.instruction_service import update_instruction
    data = request.json
    allowed = {"action", "activity", "contact_name", "start_date", "end_date", "original_text", "is_exception", "owner_confirmed"}
    if data.keys() - allowed or data.get("owner_confirmed", True) is not True:
        raise BadRequest()
    result = update_instruction(instruction_id, data)
    if not result:
        raise NotFound()
    return jsonify(success=True, instruction=result)


@api.delete("/api/owner-profile/instructions/<instruction_id>")
def revoke_owner_instruction(instruction_id):
    from intelligence.instruction_service import revoke_instruction
    if not revoke_instruction(instruction_id):
        raise NotFound()
    return jsonify(success=True)


@api.get("/api/dispatches")
def dispatches():
    auto.sweep()
    return page(auto.drafts, {"dispatch_id": {"$exists": True}}, {"claim_id": 0})


@api.post("/api/dispatches/<key>/cancel")
def cancel(key):
    result = auto.drafts.update_one({"dispatch_id": key, **auto.CANCELLABLE},
                                     {"$set": {"delivery_status": "CANCELLED","updated_at":auto.now(),"failure_reason":"Owner cancelled"}})
    if not result.matched_count:
        raise Conflict()
    return jsonify(success=True, delivery_status="CANCELLED")


@api.get("/api/device/pending")
def pending():
    auto.sweep()
    limit = int(request.args.get("limit", 30))
    if not 1 <= limit <= 100:
        raise BadRequest()
    query = {"delivery_status": "QUEUED"}
    if "before" in request.args:
        query["_id"] = {"$lt": oid(request.args["before"])}
    rows = []
    fields = ("_id", "notification_id", "capture_id", "recipient_reference", "dispatch_id",
              "expires_at", "notification_title", "notification_text", "device_notification", "simulation")
    for job in auto.drafts.find(query).sort("_id", -1):
        if not auto.offer_to_device(job):
            continue
        row = {field: job[field] for field in fields if field in job}
        row["package_name"] = (row.get("device_notification") or {}).get("package_name", "com.whatsapp")
        row["requires_observed_recipient_reference"] = not job.get("simulation", True)
        row["requires_notification_target_binding"] = not job.get("simulation", True)
        if not job.get("simulation", True) and job.get("approval_source") == "HUMAN":
            row["supported_notification_target_modes"] = ["EXACT_KEY", "TITLE_TEXT"]
        rows.append(row)
        if len(rows) > limit:
            break
    cursor = rows[limit - 1]["_id"] if len(rows) > limit else None
    return jsonify(success=True, items=rows[:limit], next_cursor=cursor)


@api.post("/api/device/<key>/claim")
@api.post("/api/device/<key>/report")
def execution(key):
    job = auto.transition(key, request.json, claim=request.path.endswith("/claim"))
    result = dict(delivery_status=job["delivery_status"], simulation=job.get("simulation", True))
    if job["delivery_status"] == "CANCELLED" and job.get("failure_details"):
        result.update(failure_reason=job["failure_reason"], failure_details=job["failure_details"])
    if job["delivery_status"] == "CLAIMED":
        result.update(claim_id=job["claim_id"],
                      capture_id=job.get("capture_id"), recipient_reference=job.get("recipient_reference"),
                      notification_title=job.get("notification_title"), notification_text=job.get("notification_text"),
                      device_notification=job.get("device_notification", {}),
                      package_name=(job.get("device_notification") or {}).get("package_name", "com.whatsapp"),
                      lease_until=job["lease_until"])
        if job.get("notification_target_mode") == "TITLE_TEXT":
            result.update(notification_target_mode="TITLE_TEXT", reply_authorized=bool(job.get("reply_authorized_at")))
            if job.get("reply_authorized_at"):
                result.update(approved_reply=job["approved_reply"],
                              reply_authorization_until=job["reply_authorization_until"])
        else:
            result["approved_reply"] = job["approved_reply"]
    return jsonify(success=True, **result)


def task_fields(data):
    if not data or data.keys() - {"title", "due_date", "remind_at", "status", "confirmed", "conversation_id"}:
        raise BadRequest()
    fields = dict(data)
    if "title" in fields:
        fields["title"] = string(fields["title"])
    if "conversation_id" in fields:
        fields["conversation_id"] = oid(fields["conversation_id"])
        required(db.conversations.find_one({"_id": fields["conversation_id"]}))
    if "confirmed" in fields and type(fields["confirmed"]) is not bool:
        raise BadRequest()
    if fields.get("status", "PENDING") not in ("PENDING", "COMPLETED", "CANCELLED"):
        raise BadRequest()
    for key in ("due_date", "remind_at"):
        if key in fields:
            stamp = datetime.fromisoformat(string(fields[key]))
            if not stamp.tzinfo:
                raise BadRequest()
            fields[key] = stamp.astimezone(timezone.utc)
    if "remind_at" in fields:
        fields["notified"] = False
    return fields


@api.route("/api/tasks", methods=["GET", "POST"])
@api.route("/api/reminders", methods=["GET", "POST"])
def tasks():
    reminder = request.path.endswith("reminders")
    if request.method == "GET":
        return page(db.tasks, {"remind_at": {"$exists": True}} if reminder else {})
    fields = task_fields(request.json)
    if "title" not in fields or (reminder and "remind_at" not in fields):
        raise BadRequest()
    item = {"created_at": auto.now(), "confirmed": True, "status": "PENDING", "kind": "MANUAL",
            "source_message_ids": [], **fields}
    db.tasks.insert_one(item)
    return jsonify(success=True, task=item), 201


@api.patch("/api/tasks/<key>")
@api.patch("/api/reminders/<key>")
def change_task(key):
    fields = task_fields(request.json)
    if "conversation_id" in fields:
        raise BadRequest()
    item = db.tasks.find_one_and_update({"_id": oid(key)}, {"$set": fields}, return_document=ReturnDocument.AFTER)
    return jsonify(success=True, task=required(item))


@api.get("/api/alerts")
def alerts():
    tick()
    return page(db.alerts)


@api.get("/api/attention")
def attention_items():
    from config.buffer_settings import ENABLE_STAGE2_ATTENTION
    if not ENABLE_STAGE2_ATTENTION:
        return jsonify(success=True, enabled=False, items=[])
    status = request.args.get("status")
    query = {"status": status} if status else {"status": {"$in": ["OPEN", "ACKNOWLEDGED"]}}
    if request.args.get("before"):
        query["_id"] = {"$lt": oid(request.args["before"])}
    limit = min(int(request.args.get("limit", 30)), 100)
    if limit < 1:
        raise BadRequest()
    rows = list(db.attention_items.find(query).sort("_id", -1).limit(limit + 1))
    cursor = rows[limit - 1]["_id"] if len(rows) > limit else None
    return jsonify(success=True, enabled=True, items=rows[:limit], next_cursor=cursor)


@api.patch("/api/attention/<key>")
def update_attention(key):
    from config.buffer_settings import ENABLE_STAGE2_ATTENTION
    from services.attention_service import update_lifecycle
    if not ENABLE_STAGE2_ATTENTION:
        raise Conflict()
    if not request.json or request.json.keys() != {"status"}:
        raise BadRequest()
    try:
        item = update_lifecycle(oid(key), request.json["status"])
    except ValueError:
        raise BadRequest() from None
    if not item:
        raise Conflict()
    return jsonify(success=True, item=item)


@api.patch("/api/alerts/<key>")
def mark_read(key):
    if type(request.json.get("read")) is not bool:
        raise BadRequest()
    status = request.json.get("status","REVIEWED" if request.json["read"] else "OPEN")
    if status not in ("OPEN","ACKNOWLEDGED","REVIEWED","DISMISSED"):
        raise BadRequest()
    required(db.alerts.find_one_and_update({"_id": oid(key)}, {"$set": {"read": request.json["read"],"status":status}}))
    return jsonify(success=True)

@api.post("/api/alerts/acknowledge-all")
def acknowledge_all_alerts():
    result = db.alerts.update_many({"status":{"$in":["OPEN","ACKNOWLEDGED"]}},
                                   {"$set":{"status":"ACKNOWLEDGED","read":True,"acknowledged_at":auto.now()}})
    return jsonify(success=True, acknowledged=result.modified_count)

@api.get("/api/messages/<mid>")
def source(mid):
    message_id = oid(mid)
    item = required(db.messages.find_one({"_id":message_id}, {"notification_id":0,"recipient_reference":0}))
    record = db.message_analysis.find_one({"$or":[{"message_id":item["_id"]},{"incoming_ids":item["_id"]}]})
    context_sources = []
    batch_metrics = None
    if record:
        source_ids = [ObjectId(str(value)) for value in record.get("source_message_ids", [])
                      if ObjectId.is_valid(str(value)) and str(value) != str(message_id)]
        if source_ids:
            context_sources = list(db.messages.find(
                {"_id":{"$in":source_ids},"conversation_id":item["conversation_id"]},
                {"sender_name":1,"content":1,"received_at":1,"direction":1,"source":1,
                 "message_type":1}).sort("received_at", 1).limit(30))
        batch_id = record.get("batch_id")
        if batch_id:
            batch = db.analysis_batches.find_one({"batch_id":batch_id}, {"metrics":1}) or {}
            batch_metrics = batch.get("metrics")
    attention_item = db.attention_items.find_one(
        {"source_message_ids":str(message_id)},
        {"kind":1,"severity":1,"status":1,"recommendation":1,"policy_status":1,
         "deterministic_signals":1,"uncertainty":1,"uncertainty_indicators":1,
         "semantic_interpretation":1,"semantic_validation":1,"source_message_ids":1,
         "context_completeness":1,"created_at":1,"updated_at":1})
    return jsonify(success=True, message=item, analysis=record, context_sources=context_sources,
                   batch_metrics=batch_metrics, attention_item=attention_item)


@api.get("/api/reply-drafts/history")
def history():
    from datetime import timedelta
    auto.drafts.update_many({"approval_status":"PENDING_APPROVAL","created_at":{"$lte":auto.now()-timedelta(hours=24)}},
                            {"$set":{"approval_status":"EXPIRED"}})
    status = request.args.get("status","PENDING_APPROVAL")
    return page(auto.drafts, {"approval_status":status}, {"claim_id":0,"recipient_reference":0,"notification_id":0})


@api.get("/api/reply-drafts/<did>/delivery-review")
def delivery_review(did):
    draft = required(auto.drafts.find_one({"_id": oid(did)}))
    source = db.messages.find_one({"_id": draft["message_id"], "conversation_id": draft["conversation_id"]}) or {}
    contact = db.conversations.find_one({"_id": draft["conversation_id"]}) or {}
    cfg = auto.settings()
    prepared = {**draft, "simulation": cfg["simulation"], "capture_id": source.get("capture_id"),
                "approval_source": "HUMAN", "owner_confirmation": None}
    block_reason = auto.missing_dispatch_binding(draft, source) or auto.delivery_block_reason(prepared, review=True)
    return jsonify(success=True, version=draft["version"],
                   dispatch_mode=auto.dispatch_mode(cfg), block_reason=block_reason,
                   capture_id=source.get("capture_id"), recipient_reference=source.get("recipient_reference"),
                   recipient_name=contact.get("display_name") or source.get("sender_name"),
                   notification_title=source.get("notification_title"),
                   notification_text=source.get("notification_text"),
                   confirmation_required=not cfg["simulation"] and source.get("device_direction") is None,
                   single_source=draft.get("incoming_ids") == [source.get("_id")])


@api.patch("/api/reply-drafts/<did>/text")
def revise(did):
    from repositories.reply_draft_repository import correction
    from datetime import timedelta
    version = request.json.get("version")
    if type(version) is not int:
        raise BadRequest()
    key = {"_id":oid(did),"version":version,"approval_status":"PENDING_APPROVAL",
           "created_at":{"$gt":auto.now()-timedelta(hours=24)}}
    with auto.lock:
        stamp = auto.now()
        text = string(request.json.get("text"), 3000)
        draft = auto.drafts.find_one(key)
        if not draft:
            raise Conflict()
        events = {"provenance_history": {"kind": "draft_revised", "at": stamp}}
        if draft.get("generated_reply") and draft["generated_reply"] != text:
            events["feedback"] = correction(draft, text, stamp)
        if not auto.drafts.update_one(key, {"$set": {"generated_reply": text, "updated_at": stamp},
                                             "$inc": {"version": 1}, "$push": events}).matched_count:
            raise Conflict()
    return jsonify(success=True)

@api.get("/api/analytics")
def analytics():
    from services.analytics import report
    if request.args.get("unit","day") not in ("day","week","month","year"):
        raise BadRequest()
    return jsonify(success=True, **report(request.args,oid(request.args["cid"]) if request.args.get("cid") else None))


@api.get("/api/conversations/<cid>/summary")
def summary(cid):
    from repositories.summary_repository import get_summary
    return jsonify(success=True, summary=(get_summary(oid(cid)) or {}).get("summary"))

@api.get("/api/agent/health")
def worker_health():
    from flask import current_app
    from config import buffer_settings as config
    from urllib.request import urlopen
    import json
    try:
        with urlopen("http://127.0.0.1:11434/api/tags",timeout=1) as result:
            available = any(m.get("name")==config.PRODUCTION_MODEL for m in json.load(result)["models"])
    except (OSError, ValueError, KeyError):
        available = False
    return jsonify(success=True, model=available, production_model=config.PRODUCTION_MODEL,
                   assistant_model=config.ASSISTANT_MODEL, assistant_model_profile=config.ASSISTANT_MODEL_PROFILE,
                   workers=[w.is_alive() for w in current_app.extensions.get("agent_workers",[])],
                   debounce=config.BUFFER_DEBOUNCE_SECONDS, maximum_wait=config.BUFFER_MAX_WAIT_SECONDS,
                   maximum_messages=config.BUFFER_MAX_MESSAGES)





@api.post("/api/device/dispatch")
@api.post("/api/device/ack")
def device_operation():
    from services.device import acknowledge, dispatch
    body = request.get_json()
    result = acknowledge(body) if request.path.endswith("/ack") else dispatch(body, clean)
    response = jsonify(result)
    response.headers["Cache-Control"] = "no-store"
    return response
