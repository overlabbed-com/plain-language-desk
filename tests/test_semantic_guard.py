"""R-33 advisory semantic guard: config, coverage, abstention, and failures."""

from __future__ import annotations

import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from plain_language_desk.runtime import metrics, reset_runtime_state
from plain_language_desk.semantic import (
    SemanticConfigError,
    SemanticGuardConfig,
    align_sentences,
    check_semantic_equivalence,
    endpoint_scope,
    load_semantic_config,
    normalize_label,
    validate_semantic_config,
)

SEMANTIC_ENV = [
    "SEMANTIC_CHECK_ENABLED", "SEMANTIC_ENDPOINT", "SEMANTIC_BASE_URL",
    "SEMANTIC_MODEL", "SEMANTIC_REVISION", "SEMANTIC_WEIGHT_HASH",
    "SEMANTIC_WEIGHT_LICENSE", "SEMANTIC_OWNER", "SEMANTIC_APPROVAL",
    "SEMANTIC_NO_RETENTION", "SEMANTIC_TIMEOUT", "SEMANTIC_MAX_PAIRS",
    "SEMANTIC_MAX_CHARS", "SEMANTIC_MAX_PAIR_TOKENS", "SEMANTIC_MIN_COVERAGE",
    "SEMANTIC_LANGUAGE", "SEMANTIC_API_KEY", "ALLOW_INSECURE_INFERENCE",
]

EMPTY_KEYS = {
    "status", "advisory", "reason_code", "pairs_checked", "flagged",
    "unassessed", "sentence_coverage",
}


@pytest.fixture(autouse=True)
def clean_semantic_env(monkeypatch):
    for name in SEMANTIC_ENV:
        monkeypatch.delenv(name, raising=False)
    reset_runtime_state()
    yield
    reset_runtime_state()


class StubServer:
    def __init__(self, handler_fn):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                try:
                    body = json.loads(raw.decode("utf-8") or "{}")
                except ValueError:
                    body = {}
                outer.requests.append({"path": self.path, "body": body, "headers": dict(self.headers)})
                result = handler_fn(body, outer)
                delay = result.get("delay")
                if delay:
                    time.sleep(delay)
                status = int(result.get("status", 200))
                if "raw" in result:
                    payload = result["raw"]
                    if isinstance(payload, str):
                        payload = payload.encode("utf-8")
                else:
                    payload = json.dumps(result.get("json", {})).encode("utf-8")
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(self, *args):
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


@pytest.fixture
def make_stub():
    servers = []

    def _make(handler_fn):
        server = StubServer(handler_fn)
        servers.append(server)
        return server

    yield _make
    for server in servers:
        server.close()


def both_labels(label, score=0.97):
    def handler(body, _server):
        return {"json": [{"label": label, "score": score} for _ in body.get("pairs", [])]}
    return handler


def configure_env(monkeypatch, base_url, **overrides):
    values = {
        "SEMANTIC_CHECK_ENABLED": "1",
        "SEMANTIC_ENDPOINT": base_url,
        "SEMANTIC_MODEL": "stub-nli",
        "SEMANTIC_REVISION": "rev-2026-01",
        "SEMANTIC_WEIGHT_HASH": "sha256:abc123",
        "SEMANTIC_WEIGHT_LICENSE": "Apache-2.0",
        "SEMANTIC_OWNER": "platform-team",
        "SEMANTIC_TIMEOUT": "5.0",
        "SEMANTIC_LANGUAGE": "en",
    }
    values.update({key: str(value) for key, value in overrides.items()})
    for key, value in values.items():
        monkeypatch.setenv(key, value)


def test_disabled_by_default_returns_not_checked():
    import asyncio
    result = asyncio.run(check_semantic_equivalence("The valve is open.", "The valve is closed."))
    assert set(result) == EMPTY_KEYS
    assert result["status"] == "not_checked"
    assert result["advisory"] is True
    assert result["reason_code"] == "disabled"
    assert result["pairs_checked"] == result["flagged"] == result["unassessed"] == 0
    assert result["sentence_coverage"] == 0.0
    assert "semantic_guard_status_total" in metrics.render()
    assert 'model="unset"' in metrics.render()
    assert 'status="not_checked"' in metrics.render()


def test_local_endpoint_request_shape_and_clean_paraphrase(monkeypatch, make_stub, caplog):
    import asyncio
    caplog.set_level(logging.INFO, logger="plain_language_desk.events")
    stub = make_stub(both_labels("entailment", 0.98))
    configure_env(monkeypatch, stub.base_url)
    original = "The operator must check the valve before work starts."
    candidate = "Before work starts, the operator must check the valve."
    result = asyncio.run(check_semantic_equivalence(original, candidate))
    assert len(stub.requests) == 1
    request = stub.requests[0]
    assert request["path"] == "/nli"
    assert request["body"]["model"] == "stub-nli"
    assert request["body"]["pairs"] == [
        {"premise": original, "hypothesis": candidate},
        {"premise": candidate, "hypothesis": original},
    ]
    assert result["status"] == "advisory"
    assert result["advisory"] is True
    assert result["reason_code"] == "no_contradiction_found"
    assert result["model"] == "stub-nli"
    assert result["revision"] == "rev-2026-01"
    assert result["weight_hash"] == "sha256:abc123"
    assert result["weight_license"] == "Apache-2.0"
    assert result["owner"] == "platform-team"
    assert result["endpoint_scope"] == "local"
    assert result["pairs_checked"] == 1
    assert result["flagged"] == 0
    assert result["unassessed"] == 0
    assert result["total_sentences"] == 2
    assert result["sentence_coverage"] == 1.0
    assert result["min_coverage"] == 1.0
    assert result["clean_summary_allowed"] is True
    assert result["display_text"] == "no contradiction found by this model"
    assert "passed" not in result
    assert "meaning_verified" not in result
    pair = result["per_pair"][0]
    assert pair["status"] == "assessed"
    assert pair["verdict"] == "entailed"
    assert pair["flagged"] is False
    assert pair["forward"]["direction"] == "original_to_candidate"
    assert pair["forward"]["label"] == "entailment"
    assert pair["forward"]["score"] == 0.98
    assert pair["reverse"]["direction"] == "candidate_to_original"
    assert pair["reverse"]["label"] == "entailment"
    assert pair["source_span"] == {"start": 0, "end": len(original), "line": 1, "column": 1}
    assert pair["candidate_span"] == {"start": 0, "end": len(candidate), "line": 1, "column": 1}
    assert pair["model"] == "stub-nli" and pair["revision"] == "rev-2026-01"
    rendered = metrics.render()
    assert 'semantic_guard_status_total{model="stub-nli",status="advisory"} 1' in rendered
    assert "operator must check the valve" not in caplog.text
    assert original not in caplog.text


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("entailment", "entailment"), ("ENTAIL", "entailment"), ("0", "entailment"),
        (0, "entailment"), ("neutral", "neutral"), ("not established", "neutral"),
        ("LABEL_1", "neutral"), (1, "neutral"),
        ("contradiction", "contradiction"), ("CONTRADICTS", "contradiction"),
        ("label_2", "contradiction"), (2, "contradiction"), ("nonsense", None), (True, None),
    ],
)
def test_normalize_label_forms(value, expected):
    assert normalize_label(value) == expected


def test_bare_integer_response_and_custom_endpoint_path(monkeypatch, make_stub):
    import asyncio
    stub = make_stub(lambda body, server: {"json": [0, 1]})
    config = {
        "enabled": True,
        "endpoint": stub.base_url + "/predict",
        "model": "stub-nli",
        "revision": "r1",
        "weight_hash": "sha256:abc",
        "weight_license": "MIT",
        "owner": "ops",
    }
    result = asyncio.run(check_semantic_equivalence("The valve is open.", "The valve is open.", config=config))
    assert stub.requests[0]["path"] == "/predict"
    pair = result["per_pair"][0]
    assert pair["forward"]["label"] == "entailment"
    assert pair["reverse"]["label"] == "neutral"
    assert pair["verdict"] == "not_established"
    assert pair["forward"]["score"] is None
    assert result["flagged"] == 0
    assert result["clean_summary_allowed"] is True


@pytest.mark.parametrize(
    ("forward_label", "reverse_label", "flagged", "verdict"),
    [
        ("contradiction", "entailment", True, "contradicted"),
        ("entailment", "contradiction", True, "contradicted"),
        ("neutral", "entailment", False, "not_established"),
        ("entailment", "neutral", False, "not_established"),
        ("entailment", "entailment", False, "entailed"),
    ],
)
def test_bidirectional_contradiction_flagged_either_direction(
    monkeypatch, make_stub, forward_label, reverse_label, flagged, verdict
):
    import asyncio
    def handler(body, server):
        return {"json": [
            {"label": forward_label, "score": 0.91},
            {"label": reverse_label, "score": 0.87},
        ]}
    stub = make_stub(handler)
    configure_env(monkeypatch, stub.base_url)
    result = asyncio.run(check_semantic_equivalence("The valve is open.", "The valve is closed."))
    assert result["status"] == "advisory"
    assert result["pairs_checked"] == 1
    assert result["flagged"] == (1 if flagged else 0)
    assert result["sentence_coverage"] == 1.0
    assert result["clean_summary_allowed"] is (not flagged)
    assert result["display_text"] == ("no contradiction found by this model" if not flagged else None)
    pair = result["per_pair"][0]
    assert pair["forward"]["label"] == forward_label
    assert pair["reverse"]["label"] == reverse_label
    assert pair["flagged"] is flagged
    assert pair["verdict"] == verdict
    if flagged:
        assert result["reason_code"] == "contradiction_flagged"
        rendered = metrics.render()
        assert 'semantic_guard_flagged_total{model="stub-nli"} 1' in rendered


def test_unmatched_original_sentence_counts_as_unassessed(monkeypatch, make_stub):
    import asyncio
    stub = make_stub(both_labels("entailment"))
    configure_env(monkeypatch, stub.base_url)
    original = "The pump is off. The operator checks the valve."
    candidate = "The operator checks the valve."
    result = asyncio.run(check_semantic_equivalence(original, candidate))
    assert result["pairs_checked"] == 1
    assert result["unassessed"] == 1
    assert result["flagged"] == 0
    assert result["total_sentences"] == 3
    assert result["sentence_coverage"] == round(2 / 3, 4)
    assert result["clean_summary_allowed"] is False
    assert result["display_text"] is None
    assert result["reason_code"] == "coverage_below_floor"
    assert len(result["per_pair"]) == 1
    assert result["per_pair"][0]["original_index"] == 1
    assert result["per_pair"][0]["candidate_index"] == 0
    assert len(stub.requests[0]["body"]["pairs"]) == 2
    rendered = metrics.render()
    assert 'semantic_guard_unassessed_total{model="stub-nli"} 1' in rendered

    monkeypatch.setenv("SEMANTIC_MIN_COVERAGE", "0.6")
    result2 = asyncio.run(check_semantic_equivalence(original, candidate))
    assert result2["min_coverage"] == 0.6
    assert result2["clean_summary_allowed"] is True
    assert result2["display_text"] == "no contradiction found by this model"


def test_unmatched_candidate_sentence_counts_as_unassessed(monkeypatch, make_stub):
    import asyncio
    stub = make_stub(both_labels("entailment"))
    configure_env(monkeypatch, stub.base_url)
    original = "The operator checks the valve."
    candidate = "The operator checks the valve. Bananas dance loudly."
    result = asyncio.run(check_semantic_equivalence(original, candidate))
    assert result["pairs_checked"] == 1
    assert result["unassessed"] == 1
    assert result["total_sentences"] == 3
    assert result["sentence_coverage"] == round(2 / 3, 4)
    assert result["clean_summary_allowed"] is False
    assert result["reason_code"] == "coverage_below_floor"


def test_over_token_limit_pair_is_unassessed_without_request(monkeypatch, make_stub):
    import asyncio
    stub = make_stub(both_labels("entailment"))
    configure_env(monkeypatch, stub.base_url, SEMANTIC_MAX_PAIR_TOKENS="5")
    original = "The operator checks the valve and the pump before work starts today."
    candidate = "Before work starts today the operator checks the pump and the valve."
    result = asyncio.run(check_semantic_equivalence(original, candidate))
    assert stub.requests == []
    assert result["status"] == "advisory"
    assert result["pairs_checked"] == 0
    assert result["flagged"] == 0
    assert result["unassessed"] == 2
    assert result["total_sentences"] == 2
    assert result["sentence_coverage"] == 0.0
    assert result["clean_summary_allowed"] is False
    assert result["display_text"] is None
    assert result["reason_code"] == "coverage_below_floor"
    assert len(result["per_pair"]) == 1
    pair = result["per_pair"][0]
    assert pair["status"] == "unassessed"
    assert pair["verdict"] == "unassessed"
    assert pair["reason"] == "over_token_limit"
    assert pair["forward"] is None and pair["reverse"] is None
    assert 'semantic_guard_unassessed_total{model="stub-nli"} 2' in metrics.render()

    monkeypatch.setenv("SEMANTIC_MIN_COVERAGE", "0.0")
    zero_floor = asyncio.run(check_semantic_equivalence(original, candidate))
    assert stub.requests == []
    assert zero_floor["pairs_checked"] == 0
    assert zero_floor["clean_summary_allowed"] is False
    assert zero_floor["display_text"] is None
    assert zero_floor["reason_code"] == "coverage_below_floor"


def test_pair_cap_marks_excess_pairs_unassessed_and_counts_cap_hit(monkeypatch, make_stub):
    import asyncio
    stub = make_stub(both_labels("entailment"))
    configure_env(monkeypatch, stub.base_url, SEMANTIC_MAX_PAIRS="1")
    original = "The pump is off. The valve is open. The operator writes the log."
    candidate = "The pump is off. The valve is open. The operator writes the log."
    result = asyncio.run(check_semantic_equivalence(original, candidate))
    assert result["status"] == "advisory"
    assert result["pairs_checked"] == 1
    assert result["unassessed"] == 4
    assert result["total_sentences"] == 6
    assert result["sentence_coverage"] == round(2 / 6, 4)
    assert result["clean_summary_allowed"] is False
    assert len(stub.requests[0]["body"]["pairs"]) == 2
    reasons = [pair["reason"] for pair in result["per_pair"]]
    assert reasons == [None, "pair_cap", "pair_cap"]
    assert [pair["status"] for pair in result["per_pair"]] == ["assessed", "unassessed", "unassessed"]
    rendered = metrics.render()
    assert 'semantic_guard_cap_hits_total{cap="pairs",model="stub-nli"} 1' in rendered
    assert 'semantic_guard_unassessed_total{model="stub-nli"} 4' in rendered


def test_content_over_limit_returns_unavailable_without_request(monkeypatch, make_stub):
    import asyncio
    stub = make_stub(both_labels("entailment"))
    configure_env(monkeypatch, stub.base_url, SEMANTIC_MAX_CHARS="10")
    result = asyncio.run(check_semantic_equivalence("The valve is open.", "The valve is closed."))
    assert stub.requests == []
    assert set(result) == EMPTY_KEYS
    assert result["status"] == "unavailable"
    assert result["reason_code"] == "content_over_limit"
    assert result["pairs_checked"] == result["flagged"] == result["unassessed"] == 0
    assert result["sentence_coverage"] == 0.0
    assert 'semantic_guard_cap_hits_total{cap="content",model="stub-nli"} 1' in metrics.render()
    assert 'semantic_guard_status_total{model="stub-nli",status="unavailable"} 1' in metrics.render()


def test_external_endpoint_requires_approval_and_no_retention(monkeypatch):
    import asyncio
    base = {
        "SEMANTIC_MODEL": "nli-model", "SEMANTIC_REVISION": "r1",
        "SEMANTIC_WEIGHT_HASH": "sha256:abc", "SEMANTIC_WEIGHT_LICENSE": "Apache-2.0",
        "SEMANTIC_OWNER": "platform-team",
        "SEMANTIC_TIMEOUT": "5.0",
        "SEMANTIC_LANGUAGE": "en",
    }
    for key, value in base.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("SEMANTIC_CHECK_ENABLED", "1")
    monkeypatch.setenv("SEMANTIC_ENDPOINT", "https://nli.example.com")
    result = asyncio.run(check_semantic_equivalence("The valve is open.", "The valve is open."))
    assert result["status"] == "unavailable"
    assert result["reason_code"] == "external_approval_required"
    monkeypatch.setenv("SEMANTIC_APPROVAL", "CHG-1234")
    result = asyncio.run(check_semantic_equivalence("The valve is open.", "The valve is open."))
    assert result["reason_code"] == "external_no_retention_required"
    monkeypatch.setenv("SEMANTIC_NO_RETENTION", "1")
    config = load_semantic_config()
    scope, url = validate_semantic_config(config)
    assert scope == "external"
    assert url == "https://nli.example.com/nli"


def test_local_and_in_cluster_endpoints_allowed_without_external_terms(monkeypatch):
    def config(endpoint):
        return SemanticGuardConfig(
            enabled=True, endpoint=endpoint, model="nli", revision="r1",
            weight_hash="sha256:abc", weight_license="Apache-2.0", owner="ops",
        )
    assert validate_semantic_config(config("http://127.0.0.1:9000")) == ("local", "http://127.0.0.1:9000/nli")
    assert validate_semantic_config(config("http://localhost:9000/nli")) == ("local", "http://localhost:9000/nli")
    assert endpoint_scope("http://10.0.0.5:8000") == "in_cluster"
    assert endpoint_scope("http://nli.default.svc.cluster.local:8000") == "in_cluster"
    assert validate_semantic_config(config("https://nli.default.svc.cluster.local:8443")) == (
        "in_cluster", "https://nli.default.svc.cluster.local:8443/nli",
    )
    with pytest.raises(SemanticConfigError) as excinfo:
        validate_semantic_config(config("http://nli.default.svc:8000"))
    assert excinfo.value.reason_code == "insecure_endpoint"
    monkeypatch.setenv("ALLOW_INSECURE_INFERENCE", "1")
    assert validate_semantic_config(config("http://nli.default.svc:8000")) == (
        "in_cluster", "http://nli.default.svc:8000/nli",
    )


def test_missing_metadata_bad_numeric_and_unsupported_language_are_unavailable(monkeypatch):
    import asyncio
    configure_env(monkeypatch, "https://nli.default.svc.cluster.local:8443")
    monkeypatch.delenv("SEMANTIC_WEIGHT_HASH")
    result = asyncio.run(check_semantic_equivalence("The valve is open.", "The valve is open."))
    assert result["status"] == "unavailable"
    assert result["reason_code"] == "misconfigured"
    assert set(result) == EMPTY_KEYS

    configure_env(monkeypatch, "https://nli.default.svc.cluster.local:8443", SEMANTIC_TIMEOUT="not-a-number")
    result = asyncio.run(check_semantic_equivalence("The valve is open.", "The valve is open."))
    assert result["status"] == "unavailable"
    assert result["reason_code"] == "misconfigured"

    configure_env(monkeypatch, "https://nli.default.svc.cluster.local:8443", SEMANTIC_LANGUAGE="de")
    result = asyncio.run(check_semantic_equivalence("The valve is open.", "The valve is open."))
    assert result["status"] == "unavailable"
    assert result["reason_code"] == "unsupported_language"


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        ({"status": 500, "json": {"error": "boom"}}, "endpoint_error"),
        ({"status": 200, "raw": "not json"}, "invalid_response"),
        ({"status": 200, "json": [{"label": "weird", "score": 0.4}, {"label": "weird", "score": 0.4}]}, "invalid_response"),
        ({"status": 200, "json": [0]}, "invalid_response"),
    ],
)
def test_endpoint_errors_return_unavailable_without_sentence_text_in_logs(monkeypatch, caplog, response, reason):
    import asyncio
    caplog.set_level(logging.INFO, logger="plain_language_desk.events")
    server_box = {}
    def handler(body, stub):
        return response
    stub = StubServer(handler)
    try:
        configure_env(monkeypatch, stub.base_url)
        original = "Secret phrase alpha about the valve."
        candidate = "Secret phrase beta about the pump."
        result = asyncio.run(check_semantic_equivalence(original, candidate))
    finally:
        stub.close()
    assert set(result) == EMPTY_KEYS
    assert result["status"] == "unavailable"
    assert result["reason_code"] == reason
    assert result["pairs_checked"] == result["flagged"] == result["unassessed"] == 0
    assert result["sentence_coverage"] == 0.0
    assert "Secret phrase" not in caplog.text
    assert 'status="unavailable"' in metrics.render()


def test_stalled_stub_returns_unavailable_within_timeout_and_counts_timeout(monkeypatch):
    import asyncio
    stub = StubServer(lambda body, server: {"json": both_labels("entailment")(body, server), "delay": 0.6})
    try:
        configure_env(monkeypatch, stub.base_url, SEMANTIC_TIMEOUT="0.12")
        started = time.monotonic()
        result = asyncio.run(check_semantic_equivalence("The valve is open.", "The valve is closed."))
        elapsed = time.monotonic() - started
    finally:
        stub.close()
    assert elapsed < 0.5
    assert result["status"] == "unavailable"
    assert result["reason_code"] == "timeout"
    assert set(result) == EMPTY_KEYS
    rendered = metrics.render()
    assert 'semantic_guard_timeouts_total{model="stub-nli"} 1' in rendered
    assert 'semantic_guard_status_total{model="stub-nli",status="unavailable"} 1' in rendered


def test_alignment_is_deterministic_and_handles_reordering():
    original = ["The pump is off.", "The operator checks the valve.", "Work begins at noon."]
    candidate = ["The operator checks the valve.", "The pump is off.", "Work begins at noon."]
    first = align_sentences(original, candidate)
    second = align_sentences(original, candidate)
    assert first == second
    assert first == [(0, 1), (1, 0), (2, 2)]
    assert align_sentences(["The valve is open."], ["Bananas dance loudly."]) == []
