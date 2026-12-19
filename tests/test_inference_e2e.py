"""End-to-end inference through a real localhost OpenAI-compatible server."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastapi.testclient import TestClient

from plain_language_desk.main import app

client = TestClient(app, raise_server_exceptions=False)
NOISY_SENTENCE = "The operator " + "very " * 18 + "checks the valve before the team starts the pump."
NOISY = " ".join([NOISY_SENTENCE] * 6)
GOOD = " ".join(["The operator checks the valve before the team starts the pump."] * 6)


class _FakeOpenAI(BaseHTTPRequestHandler):
    replies: list[dict] = []
    received: list[dict] = []

    def do_POST(self):  # noqa: N802
        self.assert_path()
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.received.append(body)
        message = self.replies.pop(0) if self.replies else {"role": "assistant", "content": GOOD}
        payload = json.dumps({
            "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def assert_path(self):
        assert self.path.endswith("/chat/completions"), self.path

    def log_message(self, *args):
        pass


def _serve(replies):
    _FakeOpenAI.replies = list(replies)
    _FakeOpenAI.received = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeOpenAI)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_port}/v1"


def test_improve_completes_a_real_inference_call_end_to_end(monkeypatch):
    server, base = _serve([{"role": "assistant", "content": GOOD}])
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base)
        monkeypatch.setenv("INFERENCE_MODEL", "fake-model")
        resp = client.post("/v1/improve", json={"text": NOISY, "mode": "full", "max_rounds": 1})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["final_score"] == 100
        assert body["passed"] is True
        assert body["complete"] is True
        assert body["text"] == GOOD
        assert body["rounds"] == 1
        assert body["preservation"]["status"] == "verified"
        assert body["provenance"]["model"] == "fake-model"
        assert "prompt_hash" in body["provenance"]
        assert body["provenance"]["usage"]["total_tokens"] == 15
        sent = _FakeOpenAI.received[-1]
        assert sent["model"] == "fake-model"
        assert [m["role"] for m in sent["messages"]] == ["system", "user"]
        assert "<<<DOCUMENT" in sent["messages"][1]["content"]
    finally:
        server.shutdown()
        server.server_close()


def test_improve_strips_leading_reasoning_blocks_and_native_fields(monkeypatch):
    server, base = _serve([{
        "role": "assistant",
        "content": "<reasoning>The text is passive and archaic.</reasoning>" + GOOD,
        "reasoning_content": "native chain of thought must not leak",
    }])
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base)
        monkeypatch.setenv("INFERENCE_MODEL", "reasoning-model")
        resp = client.post("/v1/improve", json={"text": NOISY, "mode": "full", "max_rounds": 1})
        assert resp.status_code == 200
        body = resp.json()
        assert body["text"] == GOOD
        assert "reasoning" not in body["text"].lower()
        assert "native chain" not in json.dumps(body)
    finally:
        server.shutdown()
        server.server_close()


def test_fact_dropping_model_output_is_rejected_end_to_end(monkeypatch):
    factual = (
        "It is very very very very very very very very very very very very very very very very very very very very "
        "useful to the operator who checks the valve before the team starts the pump. "
        "The operator must check the value 42 before the meeting starts. You may review the report in the shared folder."
    )
    server, base = _serve([{"role": "assistant", "content": "Use it."}])
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base)
        monkeypatch.setenv("INFERENCE_MODEL", "fake-model")
        resp = client.post("/v1/improve", json={"text": factual, "mode": "minimal", "max_rounds": 1})
        assert resp.status_code == 200
        body = resp.json()
        assert body["text"] == factual
        assert body["passed"] is False
        assert body["round_trace"][0]["reason"] == "preservation_rejected"
    finally:
        server.shutdown()
        server.server_close()
