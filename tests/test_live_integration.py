"""Explicit live Stage 1 E2E coverage (run with ``pytest -m integration``)."""
import os
import time
from datetime import date, datetime, timedelta, timezone

import pytest
import requests

pytestmark = pytest.mark.integration


def _claim_specific_synthetic_batch(database, conversation_id, message_id):
    """Avoid claiming older pending synthetic batches left by another scenario."""
    from pymongo import ReturnDocument
    now = datetime.now(timezone.utc)
    return database.analysis_batches.find_one_and_update(
        {"conversation_id": conversation_id, "message_ids": message_id, "status": "PENDING"},
        {"$set": {"status": "PROCESSING", "lease_until": now + timedelta(minutes=5)},
         "$inc": {"attempts": 1}}, return_document=ReturnDocument.AFTER)


def _flush_specific_synthetic_buffer(database, worker, conversation_id, message_id):
    """Claim only the new test conversation, independent of older test queues."""
    from pymongo import ReturnDocument
    now = datetime.now(timezone.utc)
    buffer = database.conversation_buffers.find_one_and_update(
        {"conversation_id": conversation_id, "status": "ACTIVE", "message_ids": message_id},
        [{"$set": {"status": "FLUSHING", "flush_started_at": now,
                    "flushing_message_ids": "$message_ids", "message_ids": []}}],
        return_document=ReturnDocument.AFTER)
    if not buffer:
        return None
    batch = worker.create_batch(buffer)
    if batch:
        worker.clear_flushed_messages(conversation_id, batch["message_ids"])
    return _claim_specific_synthetic_batch(database, conversation_id, message_id)


def _preflight(model):
    from config.database import check_database_connection
    check_database_connection()
    host = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
    response = requests.get(host + "/api/tags", timeout=3)
    response.raise_for_status()
    available = {row["name"] for row in response.json().get("models", [])}
    if model not in available:
        pytest.skip(f"Ollama is reachable but configured model {model!r} is unavailable; available={sorted(available)}")


@pytest.mark.parametrize("owner_context_enabled,stage2_enabled,normalization_enabled,urgent_message", [
    (owner, attention, normalization, urgent)
    for owner in (False, True) for attention in (False, True)
    for normalization in (False, True) for urgent in (False, True)])
def test_authenticated_notification_to_simulated_outbox(owner_context_enabled, stage2_enabled,
                                                        normalization_enabled, urgent_message, monkeypatch):
    from bson import ObjectId
    from config import buffer_settings
    from config.database import database
    from intelligence import instruction_service
    from intelligence import workflow as workflow_module
    from repositories.conversation_repository import get_or_create_conversation
    from repositories.message_repository import insert_message
    from repositories.contact_profile_repository import upsert_profile
    from services import message_analysis_service as worker
    from services import automation
    from app import app

    model = buffer_settings.PRODUCTION_MODEL
    _preflight(model)
    token = os.getenv("DEVICE_TOKEN") or os.getenv("WEBHOOK_TOKEN")
    if not token:
        pytest.fail("Authenticated synthetic notification requires DEVICE_TOKEN or WEBHOOK_TOKEN")
    monkeypatch.setattr(instruction_service, "ENABLE_OWNER_CONTEXT", owner_context_enabled)
    monkeypatch.setattr(buffer_settings, "ENABLE_OWNER_CONTEXT", owner_context_enabled)
    monkeypatch.setattr(buffer_settings, "ENABLE_STAGE2_ATTENTION", stage2_enabled)
    monkeypatch.setattr(workflow_module, "ENABLE_STAGE2_ATTENTION", stage2_enabled)
    monkeypatch.setattr(buffer_settings, "ENABLE_MULTILINGUAL_NORMALIZATION", normalization_enabled)
    monkeypatch.setattr(workflow_module, "ENABLE_MULTILINGUAL_NORMALIZATION", normalization_enabled)

    suffix = ObjectId()
    reference = "stage1-" + str(suffix)
    sender = "Synthetic Contact " + str(suffix)[-6:]
    cid = get_or_create_conversation("PERSONAL", "ref:" + reference, datetime.now(timezone.utc))
    database.conversations.update_one({"_id": cid}, {"$set": {"display_name": sender}})
    upsert_profile(cid, {"user_verified": True, "reply_allowed": True,
                         "auto_reply_allowed": True, "relationship_type": "FRIEND",
                         "preferred_language": "en"})
    automation.configure({"mode": "HUMAN_APPROVAL" if owner_context_enabled else "SELECTIVE_AUTO_REPLY",
                          "simulation": True, "hourly_limit": 100})
    history_id = None
    if owner_context_enabled:
        history_id = insert_message(cid, {"sender_name": "You", "message_type": "TEXT",
            "content": "Saturday cricket at 4 PM works for me.", "sender_type": "PERSONAL",
            "received_at": datetime.now(timezone.utc) - timedelta(minutes=2),
            "recipient_reference": reference, "notification_id": None})
        # This verified past conversation row is persisted history, not a new item
        # in the synthetic incoming-notification queue.
        database.messages.update_one({"_id": history_id}, {"$unset": {"pending_buffer": ""}})
    elif stage2_enabled:
        history_id = insert_message(cid, {"sender_name": sender, "message_type": "TEXT",
            "content": "We are planning cricket on Saturday.", "sender_type": "PERSONAL",
            "received_at": datetime.now(timezone.utc) - timedelta(minutes=2),
            "recipient_reference": reference, "notification_id": None})
        database.messages.update_one({"_id": history_id}, {"$unset": {"pending_buffer": ""}})
    day = date.today()
    saturday = day + timedelta(days=(5 - day.weekday()) % 7)
    if owner_context_enabled:
        instruction_service.create_instruction({"action": "ACCEPT", "activity": "cricket",
            "start_date": saturday.isoformat(), "end_date": saturday.isoformat(),
            "original_text": "Synthetic Stage 1: accept cricket on Saturday"})
    else:
        instruction_service.create_instruction({"action": "ACCEPT", "activity": "cricket",
            "start_date": saturday.isoformat(), "end_date": saturday.isoformat(),
            "original_text": "Synthetic Stage 1 disabled-flag control instruction"})

    monday = date(2027, 1, 4)
    instruction_service.create_instruction({"action": "ACCEPT", "activity": "cricket",
        "start_date": monday.isoformat(), "original_text": "Synthetic general cricket acceptance"})
    instruction_service.create_instruction({"action": "DECLINE", "activity": "cricket",
        "start_date": monday.isoformat(), "end_date": "2027-01-10",
        "original_text": "Synthetic week-wide cricket decline"})
    instruction_service.create_instruction({"action": "ACCEPT", "activity": "cricket",
        "contact_name": "Atharva", "start_date": "2027-01-09", "end_date": "2027-01-09",
        "is_exception": True, "original_text": "Synthetic Atharva Saturday exception"})
    scenario = {label: instruction_service.resolve_invitation(contact_name="Atharva", activity="cricket",
                invitation_date=monday + timedelta(days=offset))
                for label, offset in (("monday", 0), ("tuesday", 1), ("wednesday", 2),
                                      ("saturday", 5), ("sunday", 6))}
    assert [scenario[d]["action"] for d in ("monday", "tuesday", "wednesday")] == ["DECLINE"] * 3
    assert scenario["saturday"]["action"] == "ACCEPT"
    assert scenario["sunday"]["action"] == "DECLINE"

    before = time.perf_counter()
    client = app.test_client()
    response = client.post("/api/notification", headers={"X-Webhook-Token": token}, json={
        "sender": sender, "message": ("Urgently, are we still playing cricket Saturday?" if urgent_message
                                        else "Can you play cricket Saturday?"), "recipient_reference": reference,
        "notification_id": "stage1-" + str(ObjectId()), "event_id": "stage1-" + str(ObjectId()),
    })
    assert response.status_code == 200, response.get_json()
    identity = response.get_json()
    incoming_id, conversation_id = ObjectId(identity["message_id"]), ObjectId(identity["conversation_id"])
    assert conversation_id == cid
    persisted = database.messages.find_one({"_id": incoming_id})
    expected_text = "Urgently, are we still playing cricket Saturday?" if urgent_message else "Can you play cricket Saturday?"
    assert persisted and persisted["content"] == expected_text
    assert persisted["message_type"] == "TEXT" and persisted["recipient_reference"] == reference
    assert persisted["capture_provenance"]["source"] == "android_notification"
    assert persisted["capture_provenance"]["completeness"] == "INCOMPLETE"
    assert database.conversations.find_one({"_id": cid})["context_completeness"] == "INCOMPLETE"

    worker.recover_pending()
    batch = _flush_specific_synthetic_buffer(database, worker, cid, incoming_id)
    assert batch and incoming_id in batch["message_ids"]
    observed = {}
    real_run_batch = worker.run_batch
    def capture_result(*args, **kwargs):
        result = real_run_batch(*args, **kwargs)
        observed.update(result)
        return result
    monkeypatch.setattr(worker, "run_batch", capture_result)
    worker.process_batch(batch)
    elapsed = round(time.perf_counter() - before, 4)

    analysis = database.message_analysis.find_one({"incoming_ids": incoming_id})
    draft = database.reply_drafts.find_one({"message_id": incoming_id})
    message = database.messages.find_one({"_id": incoming_id})
    assert analysis is not None
    assert analysis.get("model_name") == model
    resolution = instruction_service.resolve_message_instruction(message)
    assert resolution["status"] == ("RESOLVED" if owner_context_enabled else "FEATURE_DISABLED")
    finished_batch = database.analysis_batches.find_one({"batch_id": batch["batch_id"]})
    assert finished_batch["metrics"]["llm_inference_seconds"] > 0
    assert message.get("pending_buffer") is None
    attention_item = database.attention_items.find_one({"source_message_ids": str(incoming_id)})
    assert (attention_item is not None) is stage2_enabled
    if attention_item:
        assert attention_item["authorized_action"] is False
        assert attention_item["policy_status"] == "SOURCE_LINKED_REVIEW_ONLY"
        assert attention_item["context_completeness"] == "INCOMPLETE"
        assert attention_item["kind"] == ("URGENT_REVIEW" if urgent_message else "APPROVAL_REVIEW")
    if not owner_context_enabled and (urgent_message or observed.get("decision") != "FALLBACK_REPLY_WITH_ALERT"):
        # The live classifier may choose review, including a clarification draft.
        assert observed.get("decision") in {"REVIEW_REQUIRED", "NOTIFY_USER", "FALLBACK_REPLY_WITH_ALERT"}
        if draft:
            assert draft["approval_status"] == "PENDING_APPROVAL"
            assert draft["routing"]["reply_strategy"] in {"CLARIFICATION", "POLICY_FALLBACK"}
            assert draft["automatic_candidate"] is False and "dispatch_id" not in draft
        print({"flag": owner_context_enabled, "stage2_attention": stage2_enabled,
               "multilingual_normalization": normalization_enabled, "model": model,
               "latency_seconds": elapsed, "llm_inference_seconds": finished_batch["metrics"]["llm_inference_seconds"],
               "message_kind": "urgent" if urgent_message else "ordinary",
               "decision": observed.get("decision"), "attention_kind": attention_item.get("kind") if attention_item else None,
               "outbox_status": "NOT_CREATED_BY_REVIEW_POLICY"})
        return
    assert draft is not None, {"analysis": analysis, "batch": finished_batch,
                               "workflow_decision": observed.get("decision"),
                               "workflow_reason": observed.get("decision_reason"),
                               "workflow_reply": observed.get("generated_reply")}
    assert draft["approval_status"] == "PENDING_APPROVAL"
    assert draft["message_id"] == incoming_id and draft["conversation_id"] == cid
    if history_id:
        assert history_id in [ObjectId(value) for value in draft.get("source_message_ids", [])]
    if owner_context_enabled:
        # Verify the real message workflow recorded its deterministic resolution
        # via the resulting approval draft text and persisted analysis reason.
        assert draft["generated_reply"] in {"Yes, let's do it!", "Haan, chalo!"}
    else:
        assert observed["decision"] == "FALLBACK_REPLY_WITH_ALERT"
        assert draft["generated_reply"] == "Message received."

    approved = automation.approve(draft["_id"], {"version": draft["version"],
        "approved_reply": draft["generated_reply"], "approval_status": "APPROVED"})
    match = {"match": "EXACT", "capture_id": persisted["capture_id"], "recipient_reference": reference,
        "notification_title": persisted["notification_title"], "notification_text": persisted["notification_text"],
        "package_name": "com.whatsapp", "match_count": 1}
    claimed = automation.transition(approved["dispatch_id"], match, claim=True)
    simulated = automation.transition(approved["dispatch_id"], {**match,
        "claim_id": claimed["claim_id"], "result": "SIMULATED"})
    outbox = database.reply_drafts.find_one({"_id": draft["_id"]})
    assert simulated["delivery_status"] == "SIMULATED"
    assert outbox["simulation"] is True and outbox["delivery_status"] == "SIMULATED"
    assert outbox["dispatch_id"] and not database.messages.find_one({"outgoing_verified": True,
        "recipient_reference": reference})
    print({"flag": owner_context_enabled, "stage2_attention": stage2_enabled,
           "multilingual_normalization": normalization_enabled,
           "model": model, "latency_seconds": elapsed,
           "llm_inference_seconds": finished_batch["metrics"]["llm_inference_seconds"],
           "notification_id": persisted["notification_id"], "conversation_id": str(cid),
           "message_id": str(incoming_id), "decision": analysis.get("decision"),
           "reply": draft["generated_reply"], "draft_status": draft["approval_status"],
           "outbox_status": outbox["delivery_status"], "simulation": outbox["simulation"],
           "attention_kind": attention_item.get("kind") if attention_item else None,
           "attention_id": str(attention_item["_id"]) if attention_item else None})


@pytest.mark.parametrize("normalization_enabled", [False, True])
def test_multilingual_normalization_persists_original_and_runs_in_pipeline(normalization_enabled, monkeypatch):
    """Live local translation check; a rejected translation remains a review outcome."""
    from bson import ObjectId
    from config import buffer_settings
    from config.database import database
    from intelligence import workflow as workflow_module
    from intelligence.workflow import run_batch
    from repositories.conversation_repository import get_or_create_conversation
    from repositories.message_repository import insert_message
    from repositories.contact_profile_repository import upsert_profile

    model = buffer_settings.PRODUCTION_MODEL
    _preflight(model)
    if normalization_enabled:
        _preflight(buffer_settings.MULTILINGUAL_NORMALIZATION_MODEL)
    monkeypatch.setattr(buffer_settings, "ENABLE_MULTILINGUAL_NORMALIZATION", normalization_enabled)
    monkeypatch.setattr(workflow_module, "ENABLE_MULTILINGUAL_NORMALIZATION", normalization_enabled)
    suffix = str(ObjectId())
    reference = "multilingual-" + suffix
    cid = get_or_create_conversation("PERSONAL", "ref:" + reference, datetime.now(timezone.utc))
    upsert_profile(cid, {"user_verified": True, "reply_allowed": True,
                         "auto_reply_allowed": True, "relationship_type": "FRIEND"})
    original = "आग लग गई है, जल्दी मदद करो।"
    mid = insert_message(cid, {"sender_name": "Synthetic Hindi Contact", "message_type": "TEXT",
        "content": original, "sender_type": "PERSONAL", "received_at": datetime.now(timezone.utc),
        "recipient_reference": reference, "notification_id": "ml-" + suffix,
        "capture_provenance": {"source": "synthetic_notification", "completeness": "INCOMPLETE"}})
    message = database.messages.find_one({"_id": mid})
    result = run_batch([message], batch_id="multilingual-" + suffix)
    persisted = database.messages.find_one({"_id": mid})
    metadata = persisted.get("multilingual_normalization", {})
    assert persisted["content"] == original
    assert metadata.get("original_message_id") == str(mid)
    assert metadata.get("language") == "hi"
    if normalization_enabled:
        assert metadata.get("translation_model") == buffer_settings.MULTILINGUAL_NORMALIZATION_MODEL
        assert metadata.get("translation_status") in {"TRANSLATED", "REJECTED", "FAILED"}
        if metadata["translation_status"] in {"REJECTED", "FAILED"}:
            assert result.get("decision") == "REVIEW_REQUIRED"
        if metadata["translation_status"] == "TRANSLATED":
            assert metadata.get("normalized_text")
    else:
        assert metadata.get("translation_status") == "DISABLED"
    assert database.message_analysis.find_one({"incoming_ids": mid})
    print({"normalization_enabled": normalization_enabled,
           "translation_model": metadata.get("translation_model"),
           "translation_status": metadata.get("translation_status"),
           "latency_seconds": metadata.get("latency_seconds"),
           "workflow_decision": result.get("decision"),
           "original_preserved": persisted["content"] == original,
           "normalized_text": metadata.get("normalized_text")})


def test_compact_semantics_and_medical_deterministic_safeguard_persist(monkeypatch):
    """Real local inference is persisted while deterministic emergency policy holds."""
    from bson import ObjectId
    from config import buffer_settings
    from config.database import database
    from intelligence import workflow as workflow_module
    from intelligence.workflow import run_batch
    from repositories.conversation_repository import get_or_create_conversation
    from repositories.contact_profile_repository import upsert_profile
    model=buffer_settings.PRODUCTION_MODEL
    _preflight(model)
    monkeypatch.setattr(buffer_settings,"ENABLE_STAGE2_ATTENTION",True)
    monkeypatch.setattr(workflow_module,"ENABLE_STAGE2_ATTENTION",True)
    monkeypatch.setattr(buffer_settings,"ENABLE_SEMANTIC_ATTENTION",True)
    monkeypatch.setattr(workflow_module,"ENABLE_SEMANTIC_ATTENTION",True)
    monkeypatch.setattr(buffer_settings,"ENABLE_MULTILINGUAL_NORMALIZATION",False)
    monkeypatch.setattr(workflow_module,"ENABLE_MULTILINGUAL_NORMALIZATION",False)
    reference="semantic-"+str(ObjectId())
    cid=get_or_create_conversation("PERSONAL","ref:"+reference,datetime.now(timezone.utc))
    upsert_profile(cid,{"user_verified":True,"reply_allowed":True,"auto_reply_allowed":True,
                        "relationship_type":"FRIEND"})
    original="My father collapsed and is not breathing normally."
    mid=database.messages.insert_one({"conversation_id":cid,"recipient_reference":reference,
      "sender_name":"Synthetic Contact","sender_type":"PERSONAL","message_type":"TEXT",
      "content":original,"received_at":datetime.now(timezone.utc),
      "capture_provenance":{"source":"synthetic_notification","completeness":"INCOMPLETE"}}).inserted_id
    message=database.messages.find_one({"_id":mid})
    result=run_batch([message],batch_id="semantic-"+reference)
    saved=database.messages.find_one({"_id":mid})
    analysis=database.message_analysis.find_one({"message_id":mid})
    item=database.attention_items.find_one({"source_message_ids":str(mid)})
    assert saved["content"]==original
    assert analysis and analysis.get("semantic_attention",{}).get("proposal")
    assert analysis["semantic_attention"].get("schema")=="compact_v1"
    assert item and item["kind"]=="EMERGENCY_REVIEW"
    assert item["severity"]=="HIGH"
    assert item["authorized_action"] is False
    print({"semantic_attention_enabled":True,"model":model,"workflow_decision":result.get("decision"),
           "semantic_proposal":analysis["semantic_attention"]["proposal"],
           "semantic_validation":analysis["semantic_attention"]["validation"],
           "attention_kind":item["kind"],"severity":item["severity"],"policy_status":item["policy_status"],
           "original_preserved":saved["content"]==original})


@pytest.mark.parametrize("original,expected_language,expected_attention,temporal_uncertain", [
    ("\u092e\u0947\u0930\u0947 \u092a\u093f\u0924\u093e \u0915\u094b \u0938\u093e\u0901\u0938 \u0928\u0939\u0940\u0902 \u0906 \u0930\u0939\u0940, \u0924\u0941\u0930\u0902\u0924 \u092e\u0926\u0926 \u0915\u0930\u094b\u0964", "hi", "EMERGENCY_REVIEW", False),
    ("\u0909\u0926\u094d\u092f\u093e \u0926\u0941\u092a\u093e\u0930\u0940 \u0969:\u0969\u0966 \u0935\u093e\u091c\u0924\u093e \u0916\u094b\u0932\u0940 \u0968\u0966\u096a \u092e\u0927\u094d\u092f\u0947 \u092d\u0947\u091f\u0942\u092f\u093e.", "mr", None, False),
    ("\u0915\u0932 \u0936\u093e\u092e 5:30 \u092c\u091c\u0947 \u0915\u092e\u0930\u093e 204 \u092e\u0947\u0902 \u092e\u093f\u0932\u094b\u0964", "hi", None, True),
])
def test_authenticated_pipeline_with_isolated_indictrans2_service(original, expected_language,
                                                                  expected_attention, temporal_uncertain, monkeypatch):
    """Exercise authenticated ingestion, real local translation and persisted review."""
    from bson import ObjectId
    from config import buffer_settings
    from config.database import database
    from intelligence import workflow as workflow_module
    from repositories.conversation_repository import get_or_create_conversation
    from repositories.contact_profile_repository import upsert_profile
    from services import message_analysis_service as worker
    from app import app

    model = buffer_settings.PRODUCTION_MODEL
    _preflight(model)
    try:
        health = requests.get("http://127.0.0.1:5001/health", timeout=2).json()
    except requests.RequestException:
        pytest.skip("isolated IndicTrans2 service is not running on loopback port 5001")
    if health.get("revision") != "d66a2122ad6d28184f3dc3797b652bd80ae3f65f":
        pytest.fail("translation service model revision does not match pinned experiment")
    if not health.get("loaded"):
        pytest.skip("isolated IndicTrans2 model has not been loaded by the service")
    token = os.getenv("DEVICE_TOKEN") or os.getenv("WEBHOOK_TOKEN")
    if not token:
        pytest.fail("Authenticated synthetic notification requires DEVICE_TOKEN or WEBHOOK_TOKEN")

    monkeypatch.setattr(buffer_settings, "ENABLE_MULTILINGUAL_NORMALIZATION", True)
    monkeypatch.setattr(workflow_module, "ENABLE_MULTILINGUAL_NORMALIZATION", True)
    monkeypatch.setattr(buffer_settings, "ENABLE_ISOLATED_INDIC_TRANS2", True)
    monkeypatch.setattr(workflow_module, "ENABLE_ISOLATED_INDIC_TRANS2", True)
    monkeypatch.setattr(buffer_settings, "ENABLE_STAGE2_ATTENTION", True)
    monkeypatch.setattr(workflow_module, "ENABLE_STAGE2_ATTENTION", True)
    monkeypatch.setattr(buffer_settings, "ENABLE_SEMANTIC_ATTENTION", True)
    monkeypatch.setattr(workflow_module, "ENABLE_SEMANTIC_ATTENTION", True)

    suffix = str(ObjectId())
    reference = "indic-e2e-" + suffix
    sender = "Synthetic Hindi Contact " + suffix[-6:]
    cid = get_or_create_conversation("PERSONAL", "ref:" + reference, datetime.now(timezone.utc))
    upsert_profile(cid, {"user_verified": True, "reply_allowed": True, "auto_reply_allowed": True,
                         "relationship_type": "FRIEND"})
    client = app.test_client()
    response = client.post("/api/notification", headers={"X-Webhook-Token": token}, json={
        "sender": sender, "message": original, "recipient_reference": reference,
        "notification_id": "indic-" + suffix, "event_id": "indic-" + suffix})
    assert response.status_code == 200, response.get_json()
    identity = response.get_json()
    incoming_id = ObjectId(identity["message_id"])
    assert ObjectId(identity["conversation_id"]) == cid
    stored = database.messages.find_one({"_id": incoming_id})
    assert stored and stored["content"] == original
    assert stored["capture_provenance"]["completeness"] == "INCOMPLETE"

    worker.recover_pending()
    batch = _flush_specific_synthetic_buffer(database, worker, cid, incoming_id)
    assert batch and incoming_id in batch["message_ids"]
    observed = {}
    real_run_batch = worker.run_batch
    def capture_result(*args, **kwargs):
        result = real_run_batch(*args, **kwargs)
        observed.update(result)
        return result
    monkeypatch.setattr(worker, "run_batch", capture_result)
    worker.process_batch(batch)
    persisted = database.messages.find_one({"_id": incoming_id})
    analysis = database.message_analysis.find_one({"incoming_ids": incoming_id})
    assert persisted["content"] == original
    metadata = persisted["multilingual_normalization"]
    assert metadata["translation_backend"] == "isolated_indictrans2"
    assert metadata["translation_status"] in {"TRANSLATED", "REJECTED", "FAILED"}
    assert metadata["language"] == expected_language
    if temporal_uncertain and metadata["translation_status"] == "TRANSLATED":
        assert "relative_day_term_may_mean_yesterday_or_tomorrow" in metadata["uncertainty_indicators"]
        assert "hindi_kal_temporal_direction_ambiguous" in metadata["uncertainty_indicators"]
    assert analysis and analysis.get("semantic_attention")
    item = database.attention_items.find_one({"source_message_ids": str(incoming_id)})
    if item:
        assert item["authorized_action"] is False
        assert item["context_completeness"] == "INCOMPLETE"
    if expected_attention:
        assert item and item["kind"] == expected_attention and item["severity"] == "HIGH"
    draft = database.reply_drafts.find_one({"message_id": incoming_id})
    if draft:
        assert draft["approval_status"] == "PENDING_APPROVAL"
    else:
        assert observed.get("decision") == "REVIEW_REQUIRED"
    print({"translation_status": metadata["translation_status"],
           "translation_latency_seconds": metadata.get("latency_seconds"),
           "workflow_decision": observed.get("decision"),
           "attention_kind": item.get("kind") if item else None,
           "severity": item.get("severity") if item else None,
           "approval_required": bool(draft), "authorized_action": item.get("authorized_action") if item else False,
           "original_preserved": persisted["content"] == original})


def test_authenticated_pipeline_falls_back_when_translation_service_unavailable(monkeypatch):
    from bson import ObjectId
    from config import buffer_settings
    from config.database import database
    from intelligence import workflow as workflow_module
    from repositories.conversation_repository import get_or_create_conversation
    from repositories.contact_profile_repository import upsert_profile
    from services import message_analysis_service as worker
    from app import app

    _preflight(buffer_settings.PRODUCTION_MODEL)
    token = os.getenv("DEVICE_TOKEN") or os.getenv("WEBHOOK_TOKEN")
    if not token:
        pytest.fail("Authenticated synthetic notification requires DEVICE_TOKEN or WEBHOOK_TOKEN")
    monkeypatch.setattr(buffer_settings, "ENABLE_MULTILINGUAL_NORMALIZATION", True)
    monkeypatch.setattr(workflow_module, "ENABLE_MULTILINGUAL_NORMALIZATION", True)
    monkeypatch.setattr(buffer_settings, "ENABLE_ISOLATED_INDIC_TRANS2", True)
    monkeypatch.setattr(workflow_module, "ENABLE_ISOLATED_INDIC_TRANS2", True)
    monkeypatch.setattr(buffer_settings, "INDICTRANS_SERVICE_URL", "http://127.0.0.1:5999")
    monkeypatch.setattr(buffer_settings, "ENABLE_STAGE2_ATTENTION", False)
    monkeypatch.setattr(workflow_module, "ENABLE_STAGE2_ATTENTION", False)

    suffix = str(ObjectId())
    reference = "indic-down-" + suffix
    cid = get_or_create_conversation("PERSONAL", "ref:" + reference, datetime.now(timezone.utc))
    upsert_profile(cid, {"user_verified": True, "reply_allowed": True, "auto_reply_allowed": True,
                         "relationship_type": "FRIEND"})
    original = "\u0906\u0917 \u0932\u0917 \u0917\u0908 \u0939\u0948, \u091c\u0932\u094d\u0926\u0940 \u092e\u0926\u0926 \u0915\u0930\u094b\u0964"
    response = app.test_client().post("/api/notification", headers={"X-Webhook-Token": token}, json={
        "sender": "Synthetic Offline Translation", "message": original, "recipient_reference": reference,
        "notification_id": "indic-down-" + suffix, "event_id": "indic-down-" + suffix})
    assert response.status_code == 200, response.get_json()
    mid = ObjectId(response.get_json()["message_id"])
    worker.recover_pending()
    batch = _flush_specific_synthetic_buffer(database, worker, cid, mid)
    assert batch and mid in batch["message_ids"]
    observed = {}
    real_run_batch = worker.run_batch
    def capture_result(*args, **kwargs):
        result = real_run_batch(*args, **kwargs)
        observed.update(result)
        return result
    monkeypatch.setattr(worker, "run_batch", capture_result)
    worker.process_batch(batch)
    persisted = database.messages.find_one({"_id": mid})
    analysis = database.message_analysis.find_one({"incoming_ids": mid})
    assert persisted["content"] == original
    assert persisted["multilingual_normalization"]["translation_status"] == "FAILED"
    assert "translation_failed" in persisted["multilingual_normalization"]["uncertainty_indicators"]
    assert analysis and observed.get("decision") == "REVIEW_REQUIRED"
    assert database.reply_drafts.find_one({"message_id": mid}) is None
