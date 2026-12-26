import os

from flask import Flask, jsonify, request
from bson import ObjectId
from pymongo.errors import PyMongoError

from config.database import check_database_connection, create_indexes
from preprocessing.notification_parser import notification_parser
from repositories.conversation_repository import get_or_create_conversation
from repositories.message_repository import insert_message
from services.message_analysis_service import start_worker
from services.vector_index_service import start_vector_worker
from repositories.reply_draft_repository import update_draft
from repositories.contact_profile_repository import get_profile, upsert_profile
from repositories.memory_repository import delete_memory, get_memories, update_memory
from repositories.reply_draft_repository import expire_drafts
from services.memory_service import start_memory_worker
from services.assistant_service import chat as assistant_chat
from repositories.buffer_repository import queue_stats
from repositories.batch_repository import batch_stats
from config.database import analysis_batches_collection
from datetime import datetime, timezone, timedelta
from uuid import uuid4
from repositories.assistant_repository import delete_session, list_sessions

from api import install, opaque, oid, required, string
from services import automation
from config.database import database
from werkzeug.exceptions import BadRequest, Conflict

app = Flask(__name__)
WEBHOOK_TOKEN = os.getenv("WEBHOOK_TOKEN")


def start_background_workers():
    """Start workers explicitly from the application entry point."""
    create_indexes()
    automation.sweep()
    workers = start_worker(), start_vector_worker(), start_memory_worker()
    app.extensions["agent_workers"] = workers
    return workers


install(app)


@app.after_request
def notification_status(response):
    path = request.path.rstrip("/")
    label = "/api/notification" if path == "/api/notification" else None
    if path == "/api/device/pending":
        label = "/api/device/pending"
    elif path.startswith("/api/device/") and path.rsplit("/", 1)[-1] in {"claim", "report"}:
        label = "/api/device/<dispatch>/" + path.rsplit("/", 1)[-1]
    if label:
        print(f"MacroDroid {request.method} {label} -> {response.status_code}", flush=True)
    return response


@app.post("/api/notification")
def notification():

    msg = request.get_json(silent=True) or {}
    # Establish one server-side timestamp immediately on receipt.  Never use
    # a client/device timestamp for dedupe ordering.
    received_at = datetime.now(timezone.utc)

    string(msg.get("sender"))
    string(msg.get("message"), 16000)
    # Android's numeric notification id is only slot-local and is not unique.
    # Keep the raw device metadata separate from the backend capture identity.
    device_fields = ("android_notification_id", "notification_timestamp",
                     "package_name", "notification_tag", "notification_key")
    for field in device_fields:
        if field in msg:
            opaque(msg[field])
    supplied_device_fields = [field for field in device_fields if field in msg]
    if supplied_device_fields and len(supplied_device_fields) != len(device_fields):
        raise BadRequest()
    package_name = msg.get("package_name")
    if package_name is not None and package_name not in ("com.whatsapp", "com.whatsapp.w4b"):
        raise BadRequest()
    notification_tag = msg.get("notification_tag")
    notification_key = msg.get("notification_key")
    if notification_tag == "" or notification_key == "":
        raise BadRequest()
    if "notification_timestamp" in msg and not str(msg["notification_timestamp"]).isdigit():
        raise BadRequest()
    namespace = opaque(os.getenv("WHATSAPP_ACCOUNT_NAMESPACE", "default"))
    reference = opaque(msg["recipient_reference"]) if "recipient_reference" in msg else (
        f"wa:{namespace}:{package_name}:{notification_tag}" if notification_tag else None)
    notification_id = opaque(msg["notification_id"]) if "notification_id" in msg else None
    # Legacy clients may use their stable notification_id as the event key.
    # The Android numeric android_notification_id is deliberately excluded.
    event_id = opaque(msg["event_id"]) if "event_id" in msg else notification_id
    try:
        from preprocessing.notification_parser import filter_notification
        filtered = filter_notification(msg)
        if filtered["ignored"]:
            print(f"MacroDroid notification ignored reason={filtered['reason']}", flush=True)
            return jsonify(success=True, ignored=True, reason=filtered["reason"])
        parsed_notification = notification_parser(msg, received_at=received_at)
        parsed_notification["device_notification"] = {
            key: msg.get(key) for key in device_fields if key in msg
        }
        parsed_notification["notification_slot"] = ":".join(
            str(value) for value in (namespace, package_name or "", notification_tag or "", notification_key or ""))
        parsed_notification["capture_id"] = uuid4().hex
        parsed_notification["notification_title"] = msg["sender"]
        parsed_notification["notification_text"] = msg["message"]
        if parsed_notification.get("sender_type") == "UNRESOLVED":
            parsed_notification["unresolved_identity"] = True
            parsed_notification["sender_name"] = parsed_notification.get("sender_name") or "Unresolved WhatsApp notification"
            parsed_notification["sender_type"] = "UNRESOLVED"
        conversation_name = parsed_notification.get("group_name", parsed_notification["sender_name"])
        display = conversation_name
        from repositories.conversation_repository import resolve_notification_conversation
        conversation_id = resolve_notification_conversation(
            parsed_notification["sender_type"],
            display,
            parsed_notification["received_at"],
            reference=reference, event_id=event_id,
        )
        # WhatsApp may echo a reply sent by the agent as a notification titled
        # "You". Store it as conversation history only when the device supplied
        # a stable recipient identity; never feed it back into analysis.
        if parsed_notification.get("sender_name", "").strip().casefold() == "you":
            if not reference:
                return jsonify(success=True, ignored=True, reason="outgoing_identity_unbound")
            parsed_notification["direction"] = "outgoing"
            parsed_notification["capture_provenance"] = {
                "source": "android_notification_outgoing_echo",
                "completeness": "INCOMPLETE",
                "reason": "Device identified this notification as an outgoing self-message.",
            }
            parsed_notification.update(recipient_reference=reference, notification_id=notification_id)
            mid = insert_message(conversation_id, parsed_notification, event_id=event_id)
            return jsonify(success=True, message_id=str(mid), conversation_id=str(conversation_id),
                           outgoing=True)
        from repositories.notification_dedup_repository import reserve, attach_message
        if event_id:
            prior = database.messages.find_one({"event_id": event_id}, {"_id": 1})
            if prior:
                print(f"MacroDroid duplicate event suppressed event={event_id}", flush=True)
                return jsonify(success=True, message_id=str(prior["_id"]),
                               conversation_id=str(conversation_id))
        duplicate, prior_id, dedup_key = (False, None, None)
        # A supplied notification ID is already an identity boundary. The
        # fallback is for devices that omit stable identifiers altogether.
        if not event_id and not notification_id:
            duplicate, prior_id, dedup_key = reserve(
                conversation_id, parsed_notification["sender_name"],
                parsed_notification["message_type"], parsed_notification["content"],
                received_at=received_at)
        if duplicate:
            print(f"MacroDroid duplicate suppressed conversation={conversation_id} prior={prior_id}", flush=True)
            return jsonify(success=True,
                           message_id=str(prior_id) if prior_id else None,
                           conversation_id=str(conversation_id))
        if (database.messages.count_documents({"pending_buffer": True}, limit=5000) >= 5000
                or database.analysis_batches.count_documents({"status": "PENDING"}, limit=5000) >= 5000
                or database.memory_jobs.count_documents({"status": "pending"}, limit=5000) >= 5000
                or database.vector_jobs.count_documents({"status": "pending"}, limit=10000) >= 10000):
            return jsonify(success=False, error="Queue full"), 429
        from repositories.context_provenance_repository import add_capture_source
        completeness = add_capture_source(conversation_id, "android_notification", "INCOMPLETE",
            "Notifications can omit messages and do not observe every manually sent owner reply.")
        parsed_notification["capture_provenance"] = {"source": "android_notification",
            "completeness": completeness,
            "reason": "Notifications can omit messages and manually sent outgoing replies."}
        parsed_notification.update(recipient_reference=reference, notification_id=notification_id)
        # Backend capture identity is the dispatch identity. The Android
        # numeric id remains metadata because it is reused across contacts.
        parsed_notification["notification_id"] = parsed_notification["capture_id"]
        database.conversations.update_one({"_id": conversation_id}, {"$set": {"display_name": display}})
        mid = insert_message(conversation_id, parsed_notification, event_id=event_id)
        if dedup_key:
            attach_message(dedup_key, mid)
        from services.reminders import alert
        import re
        text = parsed_notification.get("content") or ""
        flags = [
            (r"https?://|www\.", "Link received · verify destination"),
            (r"\b(upi|bank|pay|transfer|refund|money)\b", "Financial request or topic"),
            (r"\b(password|otp|passcode|pin|credential)\b", "Sensitive information · review privately"),
            (r"\b(urgent|immediately|verify now|claim now)\b.*https?://", "Possible phishing · urgent link"),
        ]
        for index,(pattern,reason) in enumerate(flags):
            if re.search(pattern,text,re.I):
                alert(f"risk:{mid}:{index}",reason,conversation_id,[mid])
        if database.messages.count_documents({"conversation_id":conversation_id,"received_at":{"$gte":automation.now()-timedelta(minutes=1)},"notification_id":{"$type":"string"}},limit=10)>=10:
            alert(f"burst:{conversation_id}:{automation.now():%Y%m%d%H%M}", "Unusual volume · ten notifications in one minute",conversation_id,[mid])
        if not reference:
            alert("identity:"+str(conversation_id), "Unverified identity · no recipient reference", conversation_id,[mid])
        return jsonify(success=True, message_id=mid, conversation_id=conversation_id)
    except ValueError:
        raise Conflict() from None


@app.get("/api/reply-drafts")
def reply_drafts():
    expire_drafts(datetime.now(timezone.utc) - timedelta(hours=24))
    drafts = list(database.reply_drafts.find({"approval_status": "PENDING_APPROVAL"}).sort("_id", -1).limit(100))
    return jsonify(success=True, drafts=drafts)


@app.patch("/api/reply-drafts/<draft_id>")
def change_reply_draft(draft_id):
    key = oid(draft_id)
    data = request.json
    status = data.get("approval_status")
    if status == "APPROVED":
        job = automation.approve(key, data)
        return jsonify(success=True, dispatch_id=job["dispatch_id"], delivery_status=job["delivery_status"])
    if status not in ("REJECTED", "EXPIRED"):
        raise BadRequest()
    if not update_draft(key, status):
        raise Conflict()
    return jsonify(success=True, approval_status=status)


@app.get("/api/conversations/<conversation_id>/profile")
def get_contact_profile(conversation_id):
    required(database.conversations.find_one({"_id": oid(conversation_id)}))
    return jsonify(success=True, profile=get_profile(oid(conversation_id)) or {})


@app.patch("/api/conversations/<conversation_id>/profile")
def change_contact_profile(conversation_id):
    cid = oid(conversation_id)
    required(database.conversations.find_one({"_id": cid}))
    flags = {"reply_allowed", "user_verified", "auto_reply_allowed", "group_allowed"}
    fields = {"relationship_type", "preferred_language", "communication_style", "commonly_discussed_topics"}
    if not request.json or request.json.keys() - flags - fields:
        raise BadRequest()
    for key, value in request.json.items():
        if key in flags:
            if type(value) is not bool:
                raise BadRequest()
        else:
            string(value)
    with automation.lock:
        profile = upsert_profile(cid, request.json)
        if profile.get("reply_allowed") is not True or profile.get("user_verified") is not True:
            database.reply_drafts.update_many({"conversation_id": cid, "delivery_status": {"$in": ["QUEUED","CLAIMED"]}},
                                             {"$set": {"delivery_status": "CANCELLED"}})
    return jsonify(success=True, profile=profile)


@app.get("/api/conversations/<conversation_id>/memories")
def list_memories(conversation_id):
    required(database.conversations.find_one({"_id": oid(conversation_id)}))
    memories = get_memories(ObjectId(conversation_id))
    for memory in memories:
        memory["_id"] = str(memory["_id"])
        memory["conversation_id"] = str(memory["conversation_id"])
    return jsonify({"success": True, "memories": memories})


@app.patch("/api/memories/<memory_id>")
def correct_memory(memory_id):
    oid(memory_id)
    if not request.json or request.json.keys() - {"content", "verification_status"}:
        raise BadRequest()
    if "content" in request.json:
        string(request.json["content"])
    if request.json.get("verification_status", "INFERRED") not in ("VERIFIED", "INFERRED"):
        raise BadRequest()
    required(update_memory(oid(memory_id), request.json))
    return jsonify(success=True)


@app.delete("/api/memories/<memory_id>")
def remove_memory(memory_id):
    oid(memory_id)
    if not delete_memory(oid(memory_id)):
        from werkzeug.exceptions import NotFound
        raise NotFound()
    return jsonify(success=True)


@app.post("/api/assistant/chat")
def assistant_chat_endpoint():
    payload = request.get_json(silent=True) or {}
    if "session_id" in payload:
        opaque(payload["session_id"])
    message = payload.get("message")
    if not isinstance(message, str) or not message.strip():
        return jsonify({"success": False, "error": "message is required"}), 400
    conversation_id = payload.get("conversation_id")
    if conversation_id is not None:
        conversation_id = oid(conversation_id)
        if not database.conversations.find_one({"_id": conversation_id}):
            return jsonify({"success": False, "error": "conversation not found"}), 404
    try:
        return jsonify({"success": True, **assistant_chat(message, payload.get("session_id"), conversation_id)})
    except OverflowError:
        return jsonify({"success": False, "error": "Context too large. Narrow the request."}), 413
    except Exception:
        return jsonify({"success": False, "error": "Assistant unavailable"}), 503


@app.get("/api/assistant/sessions")
def assistant_sessions():
    sessions = list_sessions()
    for session in sessions:
        session["_id"] = str(session["_id"])
    return jsonify({"success": True, "sessions": sessions})


@app.delete("/api/assistant/sessions/<session_id>")
def delete_assistant_session(session_id):
    if not delete_session(opaque(session_id)):
        from werkzeug.exceptions import NotFound
        raise NotFound()
    return jsonify(success=True)


@app.get("/api/agent/queue-status")
def agent_queue_status():
    automation.sweep()
    stats = {**queue_stats(), **batch_stats()}
    stats["dispatch_counts"] = {row["_id"]: row["count"] for row in database.reply_drafts.aggregate([
        {"$match": {"delivery_status": {"$exists": True}}},
        {"$group": {"_id": "$delivery_status", "count": {"$sum": 1}}}
    ])}
    completed = list(analysis_batches_collection.find(
        {"status": "COMPLETED", "created_at": {"$type": "date"},
         "finished_at": {"$type": "date"}},
        {"created_at": 1, "finished_at": 1}).limit(1000))
    durations = [(item["finished_at"] - item["created_at"]).total_seconds()
                 for item in completed]
    pending = analysis_batches_collection.find_one({"status": "PENDING", "created_at": {"$type": "date"}}, sort=[("created_at", 1)])
    stats["average_processing_time_seconds"] = round(sum(durations) / len(durations), 3) if durations else 0
    stats["oldest_pending_batch_age_seconds"] = (
        max(0, (datetime.now(timezone.utc) - pending["created_at"].replace(tzinfo=timezone.utc)).total_seconds())
        if pending else 0
    )
    return jsonify({"success": True, **stats})

if __name__ == "__main__":
    try:
        check_database_connection()
        workers = start_background_workers()
    except PyMongoError:
        print("MongoDB is unavailable. Start MongoDB before sending notifications.")
        raise SystemExit(1)
    import logging
    import signal
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        app.run(host=os.getenv("BIND_HOST", "127.0.0.1"), use_reloader=False, port=5000)
    finally:
        for worker in workers:
            worker.stop_event.set()
        for worker in workers:
            worker.join()
