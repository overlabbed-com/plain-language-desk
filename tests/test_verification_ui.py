"""R-29: honest verification contract, migration fields, and review UI contracts."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastapi.testclient import TestClient

from plain_language_desk.main import app

client = TestClient(app, raise_server_exceptions=False)
CLEAN_SENTENCE = "The operator checks the valve and the pump before the team starts work in the morning."
CLEAN = " ".join([CLEAN_SENTENCE] * 4)
NOISY_SENTENCE = "The operator " + "very " * 18 + "checks the valve before the team starts the pump."
NOISY = " ".join([NOISY_SENTENCE] * 4)


def _rewrite_server(content=CLEAN):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers["Content-Length"])
            self.rfile.read(length)
            payload = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}/v1"


def test_improve_returns_honest_verification_contract(monkeypatch):
    server, base = _rewrite_server()
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base)
        monkeypatch.setenv("INFERENCE_MODEL", "fake-writer")
        resp = client.post("/v1/improve", json={"text": NOISY, "max_rounds": 1, "mode": "full"})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["passed"] is True
        assert body["meaning_verified"] is False
        verification = body["verification"]
        assert verification["contract_version"] == "1.0"
        assert verification["form_checks"]["status"] == "verified"
        assert verification["semantic_equivalence"]["status"] == "not_checked"
        assert verification["semantic_equivalence"]["advisory"] is True
        assert verification["semantic_equivalence"]["pairs_checked"] == 0
        assert body["semantic_equivalence"] == verification["semantic_equivalence"]
        assert body["preservation"]["status"] == "verified"
        assert body["preservation"]["meaning_checked"] is False
        assert body["provenance"]["model"] == "fake-writer"
    finally:
        server.shutdown()
        server.server_close()


def test_exempt_improve_is_not_applicable_not_verified(monkeypatch):
    server, base = _rewrite_server()
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base)
        monkeypatch.setenv("INFERENCE_MODEL", "fake-writer")
        resp = client.post("/v1/improve", json={"text": "It shall be noted."})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["passed"] is None
        assert body["preservation"]["status"] == "not_applicable"
        assert body["preservation"]["checks"] == []
        assert body["verification"]["form_checks"]["status"] == "not_applicable"
        assert body["meaning_verified"] is False
    finally:
        server.shutdown()
        server.server_close()


def test_client_cannot_supply_verification_fields():
    for field in ("verification", "meaning_verified"):
        resp = client.post("/v1/improve", json={"text": CLEAN, field: True})
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "validation_error"


def test_ui_exposes_diff_packs_and_honest_verification(monkeypatch):
    monkeypatch.setenv("ENABLE_UI", "1")
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text
    assert 'id="diff-summary"' in html
    assert 'id="original-text"' in html and 'id="draft-text"' in html
    assert 'id="semantic-summary"' in html
    assert 'id="verification-notice"' in html
    assert 'id="m-model"' in html and 'id="m-tokens"' in html
    assert 'id="packs-panel"' in html and 'id="pack-list"' in html
    assert 'id="profile"' in html and 'id="audience-preset"' in html
    assert "Form checks passed; meaning not checked." in html
    assert "no contradiction found by this model" in html
    assert "innerHTML" not in html
    assert "createElement(\"del\")" in html and "createElement(\"ins\")" in html
    assert 'aria-label="Original text, removed spans marked"' in html
    assert 'aria-label="Draft text, added spans marked"' in html
    assert "function validatePack(raw)" in html
    assert "localStorage" in html and "MAX_PACK_BYTES" in html
    assert html.count("if (!reviewConfirmed()) return;") >= 3
    assert "function reviewConfirmed()" in html
    assert "draftMatchCanAct" in html
    assert "Unsupported verification contract:" in html
