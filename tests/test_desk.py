import app


def test_owner_source_view_includes_context_timing_and_attention_evidence(monkeypatch):
    from bson import ObjectId
    from datetime import datetime, timezone
    monkeypatch.setenv("USER_API_TOKEN", "synthetic-owner")
    db = app.database
    cid = ObjectId()
    now = datetime.now(timezone.utc)
    context_id = db.messages.insert_one({"conversation_id":cid,"sender_name":"Synthetic contact",
        "content":"The report is due Friday.","message_type":"TEXT","received_at":now}).inserted_id
    current_id = db.messages.insert_one({"conversation_id":cid,"sender_name":"Synthetic contact",
        "content":"Thanks, noted.","message_type":"TEXT","received_at":now}).inserted_id
    foreign_id = db.messages.insert_one({"conversation_id":ObjectId(),"sender_name":"Other",
        "content":"Must not appear.","message_type":"TEXT","received_at":now}).inserted_id
    batch_id = "synthetic-review-batch"
    db.analysis_batches.insert_one({"batch_id":batch_id,"metrics":{"queue_wait_seconds":0.4,
        "llm_inference_seconds":1.2,"total_processing_seconds":1.8,"context":{"tokens":42}}})
    db.message_analysis.insert_one({"message_id":current_id,"incoming_ids":[current_id],
        "conversation_id":cid,"batch_id":batch_id,"source_message_ids":[str(context_id),str(foreign_id)],
        "analysis":{"intent":"ACK","priority":"LOW","requires_reply":False},
        "decision":"NO_REPLY_REQUIRED","decision_reason":"No reply required",
        "approval_status":"NOT_REQUIRED"})
    db.attention_items.insert_one({"source_message_ids":[str(current_id)],"kind":"REMINDER_SUGGESTION",
        "severity":"MEDIUM","status":"OPEN","recommendation":"Review the stated deadline.",
        "policy_status":"SOURCE_LINKED_REVIEW_ONLY","deterministic_signals":["explicit_deadline_language"],
        "uncertainty_indicators":["notification_history_incomplete"]})
    response = app.app.test_client().get("/api/messages/" + str(current_id),
        headers={"Authorization":"Bearer synthetic-owner"})
    assert response.status_code == 200
    result = response.get_json()
    assert result["message"]["content"] == "Thanks, noted."
    assert [source["content"] for source in result["context_sources"]] == ["The report is due Friday."]
    assert result["batch_metrics"]["llm_inference_seconds"] == 1.2
    assert result["analysis"]["approval_status"] == "NOT_REQUIRED"
    assert result["attention_item"]["policy_status"] == "SOURCE_LINKED_REVIEW_ONLY"

def test_desk(monkeypatch):
    monkeypatch.setenv("USER_API_TOKEN","synthetic-owner")
    monkeypatch.setenv("DEVICE_TOKEN","synthetic-device")
    c=app.app.test_client()
    h={"X-Agent-Desk":"1"}
    assert c.post("/api/session",json={},headers={"Authorization":"Bearer synthetic-device"}).status_code==401
    r=c.post("/api/session",json={},headers={"Authorization":"Bearer synthetic-owner"})
    assert "HttpOnly" in r.headers["Set-Cookie"]
    assert c.get("/api/dashboard",headers=h).status_code==200
    assert c.get("/api/device/pending",headers=h).status_code==401
    assert c.get("/api/dashboard",headers={**h,"Origin":"https://invalid.example"}).status_code==403
    assert c.post("/api/settings/instruction",json={"action":"today"},headers=h).json["settings"]["instruction"]["status"]=="ACTIVE"
    assert c.post("/api/settings/instruction",json={"action":"clear"},headers=h).status_code==200
    c.delete("/api/session",headers=h)
    assert c.get("/api/dashboard",headers=h).status_code==401

def test_upload(monkeypatch):
    import io
    monkeypatch.setenv("USER_API_TOKEN","synthetic-owner")
    c=app.app.test_client()
    for flag in ("false","true","false"):
        r=c.post("/api/import",headers={"Authorization":"Bearer synthetic-owner"},data=dict(
            file=(io.BytesIO(b"12/03/2026, 09:10 - Me: Hello\nsecond line\n12/03/2026, 09:11 - Jo: <Media omitted>"),"test.txt"),
            owner="Me",name="Synthetic Jo",confirmed=flag))
        assert r.status_code==200
        assert r.json["total"]==1
        if flag=="true":
            assert r.json["inserted"]==1
    assert r.json["cleaning_report"]["duplicates"]==1
    result=c.get("/api/analytics?start=2026-03-12&end=2026-03-12",headers={"Authorization":"Bearer synthetic-owner"})
    assert result.status_code==200
    assert result.json["direction"]==[{"_id":"outgoing","count":1}]

def test_instruction_restores_selected_without_reverting_owner_changes():
    from services import automation as auto
    from bson import ObjectId
    from datetime import timedelta
    db=app.database
    saved=db.settings.find_one({"_id":"global"})
    try:
        selected=[ObjectId()]
        auto.restrict(selected)
        auto.restrict()
        auto.configure({"mode":"ANALYSIS_ONLY"})
        db.settings.update_one({"_id":"global"},{"$set":{"instruction.expires_at":auto.now()-timedelta(seconds=1)}})
        restored=auto.settings()
        assert restored["mode"]=="ANALYSIS_ONLY"
        assert restored["instruction"]["selected"]==selected
        assert restored["instruction"]["status"]=="ACTIVE"
    finally:
        if saved:
            db.settings.replace_one({"_id":"global"},saved)
        else:
            db.settings.delete_one({"_id":"global"})


