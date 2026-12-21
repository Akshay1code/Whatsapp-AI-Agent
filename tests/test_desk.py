import app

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


