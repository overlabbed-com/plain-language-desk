"""R-34 API integration: grammar/terminology stays separate from plain-language scoring."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastapi.testclient import TestClient

from plain_language_desk.main import app

client = TestClient(app, raise_server_exceptions=False)
CLEAN_SENTENCE = "The operator checks the valve and the pump before the team starts work in the morning."
CLEAN = " ".join([CLEAN_SENTENCE] * 4)
NOISY_SENTENCE = "The operator " + "very " * 18 + "checks the valve before the team starts the pump."
NOISY = " ".join([NOISY_SENTENCE] * 4)
GRAMMAR_SAMPLE = " ".join(["The team will recieve the the report today."] * 8)
SECURITY_SAMPLE = (
    "The incident response team was notified at 14:00 UTC. "
    "The security lead reviewed the KEV entry and CVSS score. "
    "TLP:AMBER handling was applied to the report. "
    "Analysts confirmed T1078 activity under ATT&CK. "
    "The team isolated the affected host from the network. "
    "The backup was validated before restoration. "
    "The incident commander will brief leadership at 16:00 UTC. "
    "The help desk holds password resets. "
    "The team preserved the evidence in the case folder."
)


def _server(content):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            body = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}/v1"


def test_grammar_disabled_is_not_checked_and_none(monkeypatch):
    server, base = _server(CLEAN)
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base)
        monkeypatch.setenv("INFERENCE_MODEL", "fake-writer")
        body = client.post("/v1/improve", json={"text": NOISY, "max_rounds": 1}).json()
        assert body["grammar"]["status"] == "not_checked"
        assert body["grammar"]["reason_code"] == "disabled"
        assert body["grammar"]["findings"] == []
        assert body["mechanics_passed"] is None
        assert body["passed"] is True
        assert body["final_score"] == 100
    finally:
        server.shutdown()
        server.server_close()


def test_grammar_error_sample_keeps_plain_language_score_100(monkeypatch):
    server, base = _server(GRAMMAR_SAMPLE)
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base)
        monkeypatch.setenv("INFERENCE_MODEL", "fake-writer")
        monkeypatch.setenv("GRAMMAR_CHECK_ENABLED", "1")
        body = client.post("/v1/improve", json={"text": GRAMMAR_SAMPLE, "max_rounds": 1}).json()
        assert body["final_score"] == 100
        assert body["grammar"]["status"] == "checked"
        assert body["grammar"]["tool"] == "plain-language-desk-rules"
        assert body["grammar"]["version"] == "1.0.0"
        assert body["grammar"]["digest"]
        assert body["grammar"]["findings"]
        categories = {item["category"] for item in body["grammar"]["findings"]}
        assert {"spelling", "grammar"} <= categories
        assert body["mechanics_passed"] is False
        first = body["grammar"]["findings"][0]
        assert {"rule_id", "category", "message", "start", "end", "line", "column", "evidence"} <= set(first)
        # The plain-language passed/band fields remain the score contract, not a grammar gate.
        assert body["band"] == "green"
        assert body["passed"] is True
    finally:
        server.shutdown()
        server.server_close()


def test_mechanics_policy_blocks_a_passing_original_with_grammar_errors(monkeypatch):
    server, base = _server(GRAMMAR_SAMPLE)
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base)
        monkeypatch.setenv("INFERENCE_MODEL", "fake-writer")
        monkeypatch.setenv("GRAMMAR_CHECK_ENABLED", "1")
        body = client.post("/v1/improve", json={
            "text": GRAMMAR_SAMPLE, "max_rounds": 1, "mechanics_policy": "mechanics_passed",
        }).json()
        assert body["final_score"] == 100
        assert body["grammar"]["status"] == "checked"
        assert body["mechanics_passed"] is False
        assert body["passed"] is False
    finally:
        server.shutdown()
        server.server_close()


def test_mechanics_policy_rejects_candidate_with_grammar_error(monkeypatch):
    bad_candidate = CLEAN.replace("checks", "recieves")
    server, base = _server(bad_candidate)
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base)
        monkeypatch.setenv("INFERENCE_MODEL", "fake-writer")
        monkeypatch.setenv("GRAMMAR_CHECK_ENABLED", "1")
        body = client.post("/v1/improve", json={
            "text": NOISY, "max_rounds": 1, "mechanics_policy": "mechanics_passed",
        }).json()
        assert body["final_score"] == 65
        assert body["passed"] is False
        assert body["round_trace"][0]["outcome"] == "rejected"
        assert body["round_trace"][0]["reason"] == "mechanics_rejected"
        assert body["grammar"]["status"] == "checked"
        assert body["mechanics_passed"] is False
    finally:
        server.shutdown()
        server.server_close()


def test_grammar_auto_fix_creates_new_candidate_reentering_gates(monkeypatch):
    bad_candidate = CLEAN.replace("checks", "recieves")
    server, base = _server(bad_candidate)
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base)
        monkeypatch.setenv("INFERENCE_MODEL", "fake-writer")
        monkeypatch.setenv("GRAMMAR_CHECK_ENABLED", "1")
        monkeypatch.setenv("GRAMMAR_AUTOFIX_ENABLED", "1")
        body = client.post("/v1/improve", json={"text": NOISY, "max_rounds": 1}).json()
        assert body["text"] == bad_candidate.replace("recieves", "receives")
        assert body["passed"] is True
        assert body["final_score"] == 100
        assert body["grammar"]["status"] == "checked"
        assert body["grammar"]["findings"] == []
        assert body["mechanics_passed"] is True
        applied = body["round_trace"][0]["auto_fix_applied"]
        assert "MISSPELLING" in applied["rule_ids"]
        assert body["verification"]["form_checks"]["status"] == "verified"
    finally:
        server.shutdown()
        server.server_close()


def test_profile_domain_terms_whitelisted_from_grammar(monkeypatch):
    server, base = _server(SECURITY_SAMPLE)
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base)
        monkeypatch.setenv("INFERENCE_MODEL", "fake-writer")
        monkeypatch.setenv("GRAMMAR_CHECK_ENABLED", "1")
        body = client.post("/v1/improve", json={
            "text": SECURITY_SAMPLE, "max_rounds": 1, "profile": "security-incident",
        }).json()
        assert body["profile"]["id"] == "security-incident"
        assert body["final_score"] == 100
        assert body["grammar"]["status"] == "checked"
        assert body["grammar"]["findings"] == []
        assert body["mechanics_passed"] is True
    finally:
        server.shutdown()
        server.server_close()
