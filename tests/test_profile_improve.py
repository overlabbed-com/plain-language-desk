"""R-32 rewrite path: profile scoring, base_result, presets, and request-term separation."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastapi.testclient import TestClient

from plain_language_desk.main import app

client = TestClient(app, raise_server_exceptions=False)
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


def _same_server(content):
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


def test_improve_profile_reports_base_result_and_reports_preset(monkeypatch):
    server, base = _same_server(SECURITY_SAMPLE)
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base)
        monkeypatch.setenv("INFERENCE_MODEL", "fake-writer")
        body = client.post("/v1/improve", json={
            "text": SECURITY_SAMPLE, "max_rounds": 1, "profile": "security-incident",
            "audience": "incident leads", "audience_preset": "incident_responder",
            "protected_terms": ["CustomTerm"],
        }).json()
        assert body["original_score"] == 100
        assert body["final_score"] == 100
        assert body["base_result"]["score"] == 73
        assert body["profile"]["id"] == "security-incident"
        assert body["audience_preset"]["id"] == "incident_responder"
        assert body["audience_preset"]["version"] == "1.0.0"
        assert body["verification"]["contract_version"] == "1.0"
        assert body["meaning_verified"] is False
        # Request protected terms are preserved for rewriting and do not change scoring.
        assert "CustomTerm" not in json.dumps(body["base_result"])
    finally:
        server.shutdown()
        server.server_close()


def test_improve_without_profile_reports_default_audience_and_base_result(monkeypatch):
    server, base = _same_server(SECURITY_SAMPLE)
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base)
        monkeypatch.setenv("INFERENCE_MODEL", "fake-writer")
        body = client.post("/v1/improve", json={
            "text": SECURITY_SAMPLE, "max_rounds": 1, "audience": "ship engineers",
        }).json()
        assert body["original_score"] == 73
        assert body["final_score"] == 73
        assert body["base_result"]["score"] == 73
        assert body["audience_preset"]["id"] == "custom"
        assert body["audience_preset"]["text"] == "ship engineers"
        assert "profile" not in body
    finally:
        server.shutdown()
        server.server_close()
