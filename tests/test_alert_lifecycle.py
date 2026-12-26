from services.reminders import alert
from config.database import database as db

def test_alert_categories_and_aggregation():
    alert("login:test", "Failed owner sign-in")
    alert("policy:test", "Reply generation disabled")
    alert("ai:test", "No supported recipient-facing answer")
    alert("identity:test", "Unverified identity · no recipient reference")
    alert("policy:test", "Reply generation disabled")
    assert db.alerts.find_one({"key":"login:test"})["category"] == "SECURITY"
    assert db.alerts.find_one({"key":"policy:test"})["category"] == "POLICY"
    assert db.alerts.find_one({"key":"ai:test"})["category"] == "AI_LIMITATION"
    assert db.alerts.find_one({"key":"identity:test"})["category"] == "IDENTITY_VERIFICATION"
    assert db.alerts.find_one({"key":"policy:test"})["occurrences"] == 2

def test_acknowledged_alert_not_active():
    alert("security:test", "Security event")
    db.alerts.update_one({"key":"security:test"},{"$set":{"status":"ACKNOWLEDGED","read":True}})
    assert db.alerts.count_documents({"key":"security:test","status":"OPEN"}) == 0
