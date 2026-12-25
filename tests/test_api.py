"""HTTP contract tests for the versioned API, UI, health, metrics, and errors."""

from fastapi.testclient import TestClient

from plain_language_desk.main import app

client = TestClient(app, raise_server_exceptions=False)

CLEAN = ("The operator checks the valve before the team starts the pump. " * 6).strip()


def test_healthz_and_ping():
    assert client.get("/healthz").status_code == 200
    assert client.get("/healthz").json() == {"ok": True}
    assert client.get("/ping").status_code == 200


def test_score_endpoint_returns_explainable_report():
    resp = client.post("/v1/score", json={"text": CLEAN, "document_id": "doc-1"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["document_id"] == "doc-1"
    assert body["ruleset"] == "faa-plain-language@1.0.0"
    assert body["version"] == "WPS/1.4"
    assert body["bar"] == 80
    assert body["score"] >= 80
    assert body["passed"] is True
    assert body["band"] == "green"
    assert body["words"] >= 50
    assert "path" not in body
    assert "conformance" in body and "limits" in body["conformance"]
    assert body["request_id"].startswith("req_")
    assert "result_hash" in body


def test_legacy_score_alias_uses_same_contract():
    resp = client.post("/score", json={"text": CLEAN})
    assert resp.status_code == 200
    assert resp.json()["passed"] is True


def test_score_rejects_empty_text_with_error_envelope():
    resp = client.post("/v1/score", json={"text": "   "})
    assert resp.status_code == 422
    error = resp.json()["error"]
    assert error["code"] == "validation_error"
    assert error["request_id"].startswith("req_")


def test_unknown_fields_are_rejected():
    resp = client.post("/v1/score", json={"text": CLEAN, "typo": True})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"


def test_code_only_input_is_exempt_across_all_rulesets():
    for ruleset in (None, "faa-plain-language", "iso-24495", "asd-ste100", "din-8581"):
        payload = {"text": "```python\nprint(1)\n```"}
        if ruleset:
            payload["ruleset"] = ruleset
        resp = client.post("/v1/score", json=payload)
        assert resp.status_code == 200, (ruleset, resp.text)
        body = resp.json()
        assert body["exempt"] is True
        assert body["score"] is None
        assert body["passed"] is None
        assert body["band"] == "exempt"
        assert body["findings"] == []


def test_unsupported_language_is_rejected():
    resp = client.post("/v1/score", json={"text": "这是一个很长的中文段落，用来测试服务是否会对非英语文本给出高分。" * 3})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "unsupported_language"


def test_language_mismatch_is_rejected_and_override_works():
    resp = client.post("/v1/score", json={"text": CLEAN, "ruleset": "din-8581"})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "language_mismatch"
    resp = client.post("/v1/score", json={"text": CLEAN, "ruleset": "din-8581", "language_override": True})
    assert resp.status_code == 200


def test_invalid_bar_is_a_validation_error_and_invalid_env_is_503(monkeypatch):
    resp = client.post("/v1/score", json={"text": CLEAN, "bar": 0})
    assert resp.status_code == 422
    monkeypatch.setenv("BAR", "abc")
    from plain_language_desk.ruleset import clear_cache
    clear_cache()
    resp = client.post("/v1/score", json={"text": CLEAN})
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "ruleset_unavailable"


def test_missing_ruleset_is_503_and_health_stays_up(monkeypatch):
    monkeypatch.setenv("RULESET_PATH", "/tmp/does-not-exist-pld-bundle")
    from plain_language_desk.ruleset import clear_cache
    clear_cache()
    resp = client.post("/v1/score", json={"text": CLEAN})
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "ruleset_unavailable"
    assert client.get("/healthz").status_code == 200
    ready = client.get("/readyz")
    assert ready.status_code == 503
    assert ready.json()["checks"]["ruleset"]["ok"] is False


def test_improve_unconfigured_engine_is_503_without_internals():
    resp = client.post("/v1/improve", json={"text": CLEAN})
    assert resp.status_code == 503
    error = resp.json()["error"]
    assert error["code"] == "model_unconfigured"
    assert "INFERENCE_BASE_URL" not in error["message"]


def test_improve_validates_rounds_mode_and_audience():
    assert client.post("/v1/improve", json={"text": CLEAN, "max_rounds": 9}).status_code == 422
    assert client.post("/v1/improve", json={"text": CLEAN, "mode": "aggressive"}).status_code == 422
    assert client.post("/v1/improve", json={"text": CLEAN, "audience": "a" * 501}).status_code == 422


def test_ruleset_discovery_and_rule_catalog():
    resp = client.get("/v1/rulesets")
    assert resp.status_code == 200
    ids = {item["id"] for item in resp.json()["rulesets"]}
    assert {"faa-plain-language", "iso-24495", "asd-ste100", "din-8581"} <= ids
    detail = client.get("/v1/rulesets/faa-plain-language").json()
    assert detail["conformance_scope"]["standard"]
    assert "WS-04" in detail["rules"]
    assert detail["rules"]["WS-04"]["examples"]["violation"]
    assert detail["rules"]["WS-04"]["examples"]["fix"]
    assert detail["rules"]["WS-03"]["examples"]["keep"]
    assert client.get("/v1/rulesets/nope").status_code == 404


def test_batch_score_aggregates():
    resp = client.post("/v1/score/batch", json={"documents": [
        {"text": CLEAN, "document_id": "a"},
        {"text": "```\nonly code\n```", "document_id": "b"},
    ]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 2
    assert body["exempt_count"] == 1
    assert body["scored_count"] == 1
    assert body["median"] == 100
    assert body["below_bar_count"] == 0


def test_readyz_reports_model_configuration(monkeypatch):
    ready = client.get("/readyz")
    assert ready.status_code == 503
    assert ready.json()["checks"]["model"]["ok"] is False
    monkeypatch.setenv("INFERENCE_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("INFERENCE_MODEL", "fake")
    ready = client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json()["ok"] is True
    assert ready.json()["checks"]["ruleset"]["integrity"]["verified"] is True


def test_metrics_and_opt_in_ui_toggle(monkeypatch):
    client.get("/healthz")
    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    assert "requests_total" in metrics.text
    assert "request_duration_seconds" in metrics.text
    assert client.get("/").status_code == 404
    assert client.get("/desk").status_code == 404
    monkeypatch.setenv("ENABLE_UI", "0")
    assert client.get("/").status_code == 404
    monkeypatch.setenv("ENABLE_UI", "1")
    ui = client.get("/")
    assert ui.status_code == 200
    assert client.get("/desk").status_code == 200
    assert "Plain-Language Desk" in ui.text
    assert "Content-Security-Policy" in ui.headers
    assert 'aria-live="polite"' in ui.text
    assert 'id="review-confirm"' in ui.text
    assert "function reviewConfirmed()" in ui.text
    assert ui.text.count("if (!reviewConfirmed()) return;") >= 3
    assert "http://" not in ui.text.split("<script>")[0]
    monkeypatch.setenv("ENABLE_UI", "true")
    assert client.get("/").status_code == 200
