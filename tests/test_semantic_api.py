"""R-33 API integration: advisory semantic guard never changes the hard gate."""

import json
import time
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastapi.testclient import TestClient

from plain_language_desk.main import app

client = TestClient(app, raise_server_exceptions=False)
CLEAN_SENTENCE = "The operator checks the valve and the pump before the team starts work in the morning."
CLEAN = " ".join([CLEAN_SENTENCE] * 4)
NOISY_SENTENCE = "The operator " + "very " * 18 + "checks the valve before the team starts the pump."
NOISY = " ".join([NOISY_SENTENCE] * 4)


def _server(mode="entailment", nli_status=200, delay=0.0):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length) or b"{}")
            if self.path.endswith("/nli"):
                if delay:
                    time.sleep(delay)
                if nli_status != 200:
                    self.send_response(nli_status)
                    self.end_headers()
                    return
                results = []
                for pair in payload.get("pairs", []):
                    label = "contradiction" if mode == "contradiction" else "entailment"
                    results.append({"label": label, "score": 0.95})
                body = json.dumps({"results": results}).encode()
            else:
                body = json.dumps({"choices": [{"message": {"content": CLEAN}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


def _configure_guard(monkeypatch, base):
    monkeypatch.setenv("SEMANTIC_CHECK_ENABLED", "1")
    monkeypatch.setenv("SEMANTIC_ENDPOINT", base)
    monkeypatch.setenv("SEMANTIC_MODEL", "stub-nli")
    monkeypatch.setenv("SEMANTIC_REVISION", "rev-1")
    monkeypatch.setenv("SEMANTIC_WEIGHT_HASH", "sha256:abc")
    monkeypatch.setenv("SEMANTIC_WEIGHT_LICENSE", "Apache-2.0")
    monkeypatch.setenv("SEMANTIC_OWNER", "test-owner")


def test_semantic_guard_reports_advisory_without_changing_passed(monkeypatch):
    server, base = _server("entailment")
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base + "/v1")
        monkeypatch.setenv("INFERENCE_MODEL", "fake-writer")
        _configure_guard(monkeypatch, base)
        resp = client.post("/v1/improve", json={"text": NOISY, "max_rounds": 1})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["passed"] is True
        assert body["preservation"]["status"] == "verified"
        assert body["meaning_verified"] is False
        semantic = body["semantic_equivalence"]
        assert semantic["status"] == "advisory"
        assert semantic["advisory"] is True
        assert semantic["model"] == "stub-nli"
        assert semantic["pairs_checked"] > 0
        assert semantic["flagged"] == 0
        assert semantic["clean_summary_allowed"] is True
        assert semantic["display_text"] == "no contradiction found by this model"
        assert body["verification"]["semantic_equivalence"] == semantic
        assert body["verification"]["form_checks"]["status"] == "verified"
    finally:
        server.shutdown()
        server.server_close()


def test_semantic_guard_flags_contradiction_but_does_not_change_passed(monkeypatch):
    server, base = _server("contradiction")
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base + "/v1")
        monkeypatch.setenv("INFERENCE_MODEL", "fake-writer")
        _configure_guard(monkeypatch, base)
        body = client.post("/v1/improve", json={"text": NOISY, "max_rounds": 1}).json()
        assert body["passed"] is True
        assert body["preservation"]["status"] == "verified"
        semantic = body["semantic_equivalence"]
        assert semantic["status"] == "advisory"
        assert semantic["flagged"] > 0
        assert semantic["display_text"] is None
        assert body["verification"]["contract_version"] == "1.0"
    finally:
        server.shutdown()
        server.server_close()


def test_semantic_guard_over_token_limit_is_unassessed(monkeypatch):
    server, base = _server("entailment")
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base + "/v1")
        monkeypatch.setenv("INFERENCE_MODEL", "fake-writer")
        _configure_guard(monkeypatch, base)
        monkeypatch.setenv("SEMANTIC_MAX_PAIR_TOKENS", "1")
        body = client.post("/v1/improve", json={"text": NOISY, "max_rounds": 1}).json()
        semantic = body["semantic_equivalence"]
        assert semantic["status"] == "advisory"
        assert semantic["pairs_checked"] == 0
        assert semantic["unassessed"] > 0
        assert semantic["clean_summary_allowed"] is False
    finally:
        server.shutdown()
        server.server_close()


def test_semantic_guard_misconfigured_and_error_are_unavailable(monkeypatch):
    server, base = _server("entailment")
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base + "/v1")
        monkeypatch.setenv("INFERENCE_MODEL", "fake-writer")
        monkeypatch.setenv("SEMANTIC_CHECK_ENABLED", "1")
        # Missing endpoint/model metadata: unavailable, scoring still works.
        body = client.post("/v1/improve", json={"text": NOISY, "max_rounds": 1}).json()
        assert body["semantic_equivalence"]["status"] == "unavailable"
        assert body["semantic_equivalence"]["reason_code"] == "misconfigured"
        assert body["passed"] is True
        # Valid config but endpoint returns 500.
        _configure_guard(monkeypatch, base)
        monkeypatch.setenv("SEMANTIC_ENDPOINT", base + "/fail")
    finally:
        server.shutdown()
        server.server_close()
    failing, fail_base = _server("entailment", nli_status=500)
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", fail_base + "/v1")
        monkeypatch.setenv("SEMANTIC_ENDPOINT", fail_base)
        body = client.post("/v1/improve", json={"text": NOISY, "max_rounds": 1}).json()
        assert body["semantic_equivalence"]["status"] == "unavailable"
        assert body["semantic_equivalence"]["reason_code"] == "endpoint_error"
        assert body["passed"] is True
    finally:
        failing.shutdown()
        failing.server_close()


def test_optional_checks_stay_inside_the_overall_request_deadline(monkeypatch):
    server, base = _server("entailment", delay=2.0)
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base + "/v1")
        monkeypatch.setenv("INFERENCE_MODEL", "fake-writer")
        _configure_guard(monkeypatch, base)
        monkeypatch.setenv("SEMANTIC_TIMEOUT", "10")
        monkeypatch.setenv("IMPROVE_DEADLINE", "0.5")
        started = time.monotonic()
        resp = client.post("/v1/improve", json={"text": NOISY, "max_rounds": 1})
        elapsed = time.monotonic() - started
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert elapsed < 1.5, elapsed
        assert body["semantic_equivalence"]["status"] == "unavailable"
        assert body["semantic_equivalence"]["reason_code"] == "deadline_exceeded"
        assert body["passed"] is True
    finally:
        server.shutdown()
        server.server_close()
