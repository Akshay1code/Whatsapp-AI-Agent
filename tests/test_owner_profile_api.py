from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "backend"))


def test_owner_preference_routes_require_owner_auth(monkeypatch):
    monkeypatch.setenv("USER_API_TOKEN", "synthetic-owner-token")
    from app import app
    client = app.test_client()
    assert client.post("/api/owner-profile/preferences", json={"value": "Concise"}).status_code == 401
    assert client.patch("/api/owner-profile/preferences/pref1", json={"value": "Concise"},
                        headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_owner_cannot_submit_unconfirmed_model_preference(monkeypatch):
    monkeypatch.setenv("USER_API_TOKEN", "synthetic-owner-token")
    from app import app
    client = app.test_client()
    result = client.post("/api/owner-profile/preferences", json={"value": "Assumed style",
        "status": "INFERRED"}, headers={"Authorization": "Bearer synthetic-owner-token"})
    assert result.status_code == 400


def test_instruction_api_persists_resolves_and_revokes(monkeypatch):
    monkeypatch.setenv("USER_API_TOKEN", "synthetic-owner-token")
    from app import app
    from intelligence.instruction_service import resolve_invitation
    from datetime import date, datetime, time
    from zoneinfo import ZoneInfo
    client = app.test_client()
    headers = {"Authorization": "Bearer synthetic-owner-token"}
    response = client.post("/api/owner-profile/instructions/extract", headers=headers,
                           json={"text": "Iss hafte cricket ke liye mana kar dena"})
    assert response.status_code == 200
    assert response.json["status"] == "READY"
    item = response.json["stored"]
    assert item["action"] == "DECLINE" and item["activity"] == "cricket"
    assert item["end_date"] is not None
    day = date.fromisoformat(item["end_date"])
    decision = resolve_invitation(contact_name="Rahul", activity="cricket", invitation_date=day,
        now=datetime.combine(day, time(12), ZoneInfo("Asia/Kolkata")))
    listed = client.get("/api/owner-profile/instructions", headers=headers)
    assert decision["instruction_id"] == item["id"] and decision["action"] == "DECLINE", (decision, listed.json)
    assert any(row["id"] == item["id"] for row in listed.json["instructions"])
    assert client.delete(f"/api/owner-profile/instructions/{item['id']}", headers=headers).status_code == 200
    after = client.get("/api/owner-profile/instructions", headers=headers).json["instructions"]
    assert next(row for row in after if row["id"] == item["id"])["status"] == "REVOKED"


def test_iso_instruction_dates_survive_response_sanitizer():
    from api import clean
    assert clean("2027-01-09") == "2027-01-09"
    assert clean("123456") == "[REDACTED]"
