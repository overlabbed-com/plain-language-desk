"""Authentication is fail-closed, constant-time, and rotateable."""

from fastapi.testclient import TestClient

from plain_language_desk.main import app

client = TestClient(app, raise_server_exceptions=False)
CLEAN = ("The operator checks the valve before the team starts the pump. " * 6).strip()


def test_anonymous_requires_explicit_flag(monkeypatch):
    monkeypatch.delenv("ALLOW_ANONYMOUS", raising=False)
    resp = client.post("/v1/score", json={"text": CLEAN})
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "auth_unconfigured"
    assert client.get("/healthz").status_code == 200


def test_token_required_when_configured(monkeypatch):
    monkeypatch.setenv("AUTH_TOKEN", "sekrit")
    missing = client.post("/v1/score", json={"text": CLEAN})
    assert missing.status_code == 401
    assert missing.headers.get("www-authenticate") == "Bearer"
    assert missing.json()["error"]["code"] == "unauthenticated"
    wrong = client.post("/v1/score", json={"text": CLEAN}, headers={"Authorization": "Bearer wrong"})
    assert wrong.status_code == 401
    ok = client.post("/v1/score", json={"text": CLEAN}, headers={"Authorization": "Bearer sekrit"})
    assert ok.status_code == 200
    assert client.get("/healthz").status_code == 200
    assert client.get("/ping").status_code == 200
    assert client.get("/metrics").status_code == 401
    mcp = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert mcp.status_code == 401


def test_token_rotation_accepts_either_token(monkeypatch):
    monkeypatch.setenv("AUTH_TOKEN", "old-token")
    monkeypatch.setenv("AUTH_TOKENS", "new-token, extra-token")
    for token in ("old-token", "new-token", "extra-token"):
        resp = client.post("/v1/score", json={"text": CLEAN}, headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 200, token


def test_readiness_fails_when_auth_unconfigured(monkeypatch):
    monkeypatch.delenv("ALLOW_ANONYMOUS", raising=False)
    ready = client.get("/readyz")
    assert ready.status_code == 503
    assert ready.json()["checks"]["auth"]["ok"] is False
