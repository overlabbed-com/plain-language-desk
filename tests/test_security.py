"""Client configuration, retry behavior, deadlines, rate limits, and caching."""

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from plain_language_desk.errors import UpstreamError
from plain_language_desk.improve import OpenAICompatClient
from plain_language_desk.main import app

client = TestClient(app, raise_server_exceptions=False)
NOISY_SENTENCE = "The operator " + "very " * 18 + "checks the valve before the team starts the pump."
NOISY = " ".join([NOISY_SENTENCE] * 6)
GOOD = " ".join(["The operator checks the valve before the team starts the pump."] * 6)


def test_config_validation_rejects_bad_values_and_reserved_keys(monkeypatch):
    with pytest.raises(ValueError):
        OpenAICompatClient("ftp://example.com/v1", "m")
    with pytest.raises(ValueError):
        OpenAICompatClient("http://example.com/v1", "m")
    with pytest.raises(ValueError):
        OpenAICompatClient("http://127.0.0.1:1/v1", "m", timeout=0)
    with pytest.raises(ValueError):
        OpenAICompatClient("http://127.0.0.1:1/v1", "m", max_retries=9)
    with pytest.raises(ValueError):
        OpenAICompatClient("http://127.0.0.1:1/v1", "m", extra_body={"messages": []})
    with pytest.raises(ValueError):
        OpenAICompatClient("http://127.0.0.1:1/v1", "m", extra_body={"model": "other"})
    monkeypatch.setenv("INFERENCE_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("INFERENCE_MODEL", "fake")
    monkeypatch.setenv("INFERENCE_EXTRA_JSON", "not json")
    with pytest.raises(ValueError):
        OpenAICompatClient.from_env()


def _server(handler_factory):
    class Handler(handler_factory):
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}/v1"


def test_401_is_not_retried():
    calls = []
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers["Content-Length"]); self.rfile.read(n)
            calls.append(1)
            self.send_response(401); self.end_headers()
    server, base = _server(H)
    try:
        api = OpenAICompatClient(base, "m", max_retries=2)
        with pytest.raises(UpstreamError) as exc:
            asyncio.run(api.complete("s", "u"))
        assert len(calls) == 1
        assert "401" in str(exc.value)
    finally:
        server.shutdown(); server.server_close()


def test_429_retries_respecting_retry_after():
    calls = []
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers["Content-Length"]); self.rfile.read(n)
            calls.append(time.monotonic())
            if len(calls) == 1:
                self.send_response(429)
                self.send_header("Retry-After", "0.1")
                self.end_headers()
                return
            payload = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers(); self.wfile.write(payload)
    server, base = _server(H)
    try:
        api = OpenAICompatClient(base, "m", max_retries=1)
        assert asyncio.run(api.complete("s", "u")) == "ok"
        assert len(calls) == 2
        assert calls[1] - calls[0] >= 0.08
    finally:
        server.shutdown(); server.server_close()


def test_invalid_json_is_not_retried():
    calls = []
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers["Content-Length"]); self.rfile.read(n)
            calls.append(1)
            self.send_response(200)
            self.send_header("Content-Length", "8")
            self.end_headers(); self.wfile.write(b"not json")
    server, base = _server(H)
    try:
        api = OpenAICompatClient(base, "m", max_retries=2)
        with pytest.raises(UpstreamError):
            asyncio.run(api.complete("s", "u"))
        assert len(calls) == 1
    finally:
        server.shutdown(); server.server_close()


def test_rate_limit_returns_429_with_retry_after(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "2")
    clean = ("The operator checks the valve before the team starts the pump. " * 6).strip()
    assert client.post("/v1/score", json={"text": clean}).status_code == 200
    assert client.post("/v1/score", json={"text": clean}).status_code == 200
    resp = client.post("/v1/score", json={"text": clean})
    assert resp.status_code == 429
    assert resp.json()["error"]["code"] == "rate_limited"
    assert int(resp.headers["retry-after"]) >= 1


def test_api_improve_deadline_and_cache(monkeypatch):
    calls = []
    delay = {"value": 0.0}
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers["Content-Length"]); self.rfile.read(n)
            calls.append(1)
            if delay["value"]:
                time.sleep(delay["value"])
            payload = json.dumps({"choices": [{"message": {"content": GOOD}}]}).encode()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers(); self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass
    server, base = _server(H)
    try:
        monkeypatch.setenv("INFERENCE_BASE_URL", base)
        monkeypatch.setenv("INFERENCE_MODEL", "fake")
        monkeypatch.setenv("MAX_ROUNDS", "1")
        monkeypatch.setenv("IMPROVE_DEADLINE", "5")
        monkeypatch.setenv("IMPROVE_CACHE_ENABLED", "1")
        first = client.post("/v1/improve", json={"text": NOISY, "max_rounds": 1, "idempotency_key": "k1"})
        assert first.status_code == 200
        assert first.json()["provenance"]["cache_hit"] is False
        second = client.post("/v1/improve", json={"text": NOISY, "max_rounds": 1, "idempotency_key": "k1"})
        assert second.status_code == 200
        assert second.json()["provenance"]["cache_hit"] is True
        assert len(calls) == 1
        third = client.post("/v1/improve", json={"text": NOISY, "max_rounds": 1, "idempotency_key": "k2"})
        assert third.status_code == 200
        assert len(calls) == 2
        # Deadline maps to 504 and does not leak internals.
        from plain_language_desk.service import clear_improve_cache
        clear_improve_cache()
        monkeypatch.setenv("IMPROVE_DEADLINE", "0.05")
        delay["value"] = 0.5
        timeout = client.post("/v1/improve", json={"text": NOISY, "max_rounds": 1})
        assert timeout.status_code == 504
        assert timeout.json()["error"]["code"] == "deadline_exceeded"
    finally:
        server.shutdown(); server.server_close()
