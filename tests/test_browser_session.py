import app


def test_session_login_bootstrap_does_not_require_existing_runtime_records(monkeypatch):
    monkeypatch.setenv("USER_API_TOKEN", "fresh-owner-token")
    client = app.app.test_client()
    response = client.post("/api/session", headers={"Authorization": "Bearer fresh-owner-token"}, json={})
    assert response.status_code == 200
    assert response.json["success"] is True
    assert "desk=" in response.headers["Set-Cookie"]


def test_session_requires_cookie_after_bootstrap(monkeypatch):
    monkeypatch.setenv("USER_API_TOKEN", "fresh-owner-token")
    client = app.app.test_client()
    assert client.get("/api/session").status_code == 401
    assert client.post("/api/session", json={}).status_code == 401
