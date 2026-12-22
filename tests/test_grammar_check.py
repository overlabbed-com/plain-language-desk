"""R-34 grammar and terminology pass: rules, whitelist, separation, sidecar."""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest

from plain_language_desk import grammar as grammar_module
from plain_language_desk.grammar import (
    GrammarConfig,
    GrammarConfigError,
    TOOL_DIGEST,
    TOOL_NAME,
    TOOL_VERSION,
    auto_fix_grammar,
    evaluate_grammar,
    load_grammar_config,
    validate_grammar_config,
)
from plain_language_desk.runtime import metrics, reset_runtime_state
from plain_language_desk.scorer import score_text

GRAMMAR_ENV = [
    "GRAMMAR_CHECK_ENABLED", "GRAMMAR_TIMEOUT", "GRAMMAR_MAX_CHARS",
    "GRAMMAR_LANGUAGETOOL_URL", "GRAMMAR_LANGUAGE", "GRAMMAR_EXPECTED_VERSION",
    "GRAMMAR_EXPECTED_DIGEST", "GRAMMAR_AUTOFIX_ENABLED",
]

FINDING_KEYS = {
    "rule_id", "category", "message", "start", "end", "line", "column",
    "evidence", "replacement",
}

SEEDED_SAMPLE = (
    "Please recieve this update about the valve check. "
    "The team will always check the the valve before the pump starts each day. "
    "They was ready when the shift began. "
    "We must keep the log near the pump,so the crew can read it. "
    "Do not skip a step when the line is busy. "
    "The crew must stop work if they see a leak. "
    "Send the report to the lead and keep a copy on site. "
    "We will review the log each day and fix any gap we find before the next shift starts."
)

CLEAN_SECURITY = (
    "The security team tracks KEV entries and CVSS scores under TLP:AMBER handling. "
    "Analysts review T1078 activity and map it to ATT&CK techniques. "
    "The KEV list guides patching before the next window."
)
SECURITY_TERMS = ["KEV", "CVSS", "TLP", "AMBER", "T1078", "ATT&CK", "TLP:AMBER"]


@pytest.fixture(autouse=True)
def clean_grammar_env(monkeypatch):
    for name in GRAMMAR_ENV:
        monkeypatch.delenv(name, raising=False)
    reset_runtime_state()
    yield
    reset_runtime_state()


def enable(monkeypatch, **extra):
    monkeypatch.setenv("GRAMMAR_CHECK_ENABLED", "1")
    for key, value in extra.items():
        monkeypatch.setenv(key, str(value))


class StubServer:
    def __init__(self, handler_fn):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                try:
                    parsed = parse_qs(raw.decode("utf-8"), keep_blank_values=True)
                    form = {key: values[0] for key, values in parsed.items()}
                except (ValueError, UnicodeDecodeError):
                    form = {}
                request = {"path": self.path, "form": form, "raw": raw.decode("utf-8", "replace")}
                outer.requests.append(request)
                result = handler_fn(request, outer)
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
                    for header, value in (result.get("headers") or {}).items():
                        self.send_header(header, value)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(self, *args):
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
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


def test_disabled_by_default_returns_not_checked_and_no_pass():
    result = evaluate_grammar("Please recieve teh report.")
    assert result["status"] == "not_checked"
    assert result["tool"] == TOOL_NAME
    assert result["version"] is None
    assert result["digest"] is None
    assert result["findings"] == []
    assert result["mechanics_passed"] is False
    assert result["reason_code"] == "disabled"
    assert "passed" not in result
    assert "verified" not in result
    assert "meaning_verified" not in result
    rendered = metrics.render()
    assert 'grammar_check_status_total{status="not_checked"' in rendered
    assert f'tool="{TOOL_NAME}"' in rendered


def test_seeded_92_word_sample_scores_100_and_gets_grammar_and_spelling_findings(monkeypatch):
    enable(monkeypatch)
    assert len(SEEDED_SAMPLE.split()) == 92
    before = asyncio.run(score_text(SEEDED_SAMPLE, bar=80))
    assert before["score"] == 100
    assert before["band"] == "green"
    result = evaluate_grammar(SEEDED_SAMPLE)
    after = asyncio.run(score_text(SEEDED_SAMPLE, bar=80))
    assert after == before
    assert result["status"] == "checked"
    assert result["tool"] == TOOL_NAME
    assert result["version"] == TOOL_VERSION
    assert result["digest"] == TOOL_DIGEST and result["digest"].startswith("sha256:")
    assert result["mechanics_passed"] is False
    assert result["reason_code"] == "findings_found"
    categories = {finding["category"] for finding in result["findings"]}
    assert {"spelling", "grammar", "punctuation"} <= categories
    rule_ids = {finding["rule_id"] for finding in result["findings"]}
    assert {"MISSPELLING", "REPEATED_WORD", "SUBJECT_VERB_WERE", "MISSING_SPACE_AFTER_PUNCTUATION"} <= rule_ids
    for finding in result["findings"]:
        assert set(finding) == FINDING_KEYS
        assert finding["category"] in grammar_module.CATEGORIES
        assert SEEDED_SAMPLE[finding["start"]:finding["end"]] == finding["evidence"]
        assert finding["line"] == 1
        assert finding["column"] == finding["start"] + 1
        assert isinstance(finding["replacement"], str)
        assert finding["message"]
    assert "passed" not in result
    assert "score" not in result
    assert "meaning_verified" not in result
    rendered = metrics.render()
    assert f'grammar_check_status_total{{status="checked",tool="{TOOL_NAME}",version="{TOOL_VERSION}"}} 1' in rendered
    assert f'grammar_check_findings_total{{category="spelling",tool="{TOOL_NAME}",version="{TOOL_VERSION}"}} 1' in rendered
    assert f'grammar_check_findings_total{{category="grammar",tool="{TOOL_NAME}",version="{TOOL_VERSION}"}} 2' in rendered


def test_clean_security_sample_with_security_terms_is_quiet(monkeypatch):
    enable(monkeypatch)
    result = evaluate_grammar(CLEAN_SECURITY, allowed_terms=SECURITY_TERMS)
    assert result["status"] == "checked"
    assert result["findings"] == []
    assert result["mechanics_passed"] is True
    assert result["reason_code"] == "ok"


def test_allowed_terms_whitelist_domain_terms_glossary_and_protected_spans(monkeypatch):
    enable(monkeypatch)
    text = "Use the Recieve product and rely on Acme,Inc for support."
    plain = evaluate_grammar(text)
    plain_ids = {finding["rule_id"] for finding in plain["findings"]}
    assert "MISSPELLING" in plain_ids
    assert "MISSING_SPACE_AFTER_PUNCTUATION" in plain_ids

    glossary = {"Recieve": "legacy product name", "Acme,Inc": "protected vendor spelling"}
    terms_list = list(glossary)
    result = evaluate_grammar(text, allowed_terms=glossary)
    assert result["findings"] == []
    assert result["mechanics_passed"] is True
    assert terms_list == ["Recieve", "Acme,Inc"]

    result2 = evaluate_grammar(text, allowed_terms=["recieve", "Acme,Inc"])
    assert result2["findings"] == []
    result3 = evaluate_grammar(text, allowed_terms="Recieve")
    assert "MISSING_SPACE_AFTER_PUNCTUATION" in {f["rule_id"] for f in result3["findings"]}
    assert "MISSPELLING" not in {f["rule_id"] for f in result3["findings"]}


def test_code_blocks_inline_code_urls_and_tables_produce_no_findings(monkeypatch):
    enable(monkeypatch)
    text = (
        "The team checks the pump each morning.\n\n"
        "```python\nrecieve teh the the x ,y\n```\n\n"
        "Use the `recieve` command and read https://example.com/recieve,teh for details.\n\n"
        "| recieve | teh |\n|---|---|\n| the the | x ,y |\n"
    )
    result = evaluate_grammar(text)
    assert result["status"] == "checked"
    assert result["findings"] == []
    assert result["mechanics_passed"] is True


def test_finding_offsets_map_to_exact_original_source(monkeypatch):
    enable(monkeypatch)
    text = "# Overview\n\n```python\nx = 1\n```\n\nThe team,uses the API often."
    result = evaluate_grammar(text)
    assert result["status"] == "checked"
    assert len(result["findings"]) == 1
    finding = result["findings"][0]
    start = text.index(",uses")
    assert finding["rule_id"] == "MISSING_SPACE_AFTER_PUNCTUATION"
    assert finding["start"] == start
    assert finding["end"] == start + 2
    assert finding["evidence"] == ",u"
    assert finding["replacement"] == ", u"
    assert finding["line"] == 7
    assert finding["column"] == 9


def test_common_misspellings_repeated_words_grammar_and_articles(monkeypatch):
    enable(monkeypatch)
    cases = {
        "We will recieve teh report.": {"MISSPELLING": ["recieve", "teh"]},
        "The team checks the the valve.": {"REPEATED_WORD": ["the the"]},
        "They was ready. We could of gone. Its a problem. More then needed.": {
            "SUBJECT_VERB_WERE": ["They was"],
            "COULD_OF": ["could of"],
            "ITS_ITS": ["Its a"],
            "THEN_THAN": ["More then"],
        },
        "Your welcome. There own copy. He don't know.": {
            "YOUR_YOURE": ["Your welcome"],
            "THEIR_THERE": ["There own"],
            "SUBJECT_VERB_AGREEMENT": ["He don't"],
        },
        "A apple, an problem, an user, a user, and an hour.": {
            "ARTICLE_A_AN": ["A apple", "an problem", "an user"],
        },
        "Send it ,now please. Done.Next. End .": {
            "SPACE_BEFORE_PUNCTUATION": [" ,", " ."],
            "MISSING_SPACE_AFTER_PUNCTUATION": [",n"],
            "MISSING_SPACE_AFTER_PERIOD": ["e.Ne"],
        },
        "We will utilize a preventative check.": {
            "TERM_PREFERRED": ["utilize", "preventative"],
        },
    }
    for text, expected in cases.items():
        result = evaluate_grammar(text)
        observed: dict[str, list[str]] = {}
        for finding in result["findings"]:
            observed.setdefault(finding["rule_id"], []).append(finding["evidence"])
        for rule_id, evidence in expected.items():
            assert observed.get(rule_id) == evidence, (text, rule_id, observed)


def test_mechanics_passed_is_exposed_from_findings_and_never_true_when_not_checked(monkeypatch):
    assert evaluate_grammar("The team checks the valve.")["mechanics_passed"] is False
    enable(monkeypatch)
    clean = evaluate_grammar("The team checks the valve.")
    assert clean["status"] == "checked"
    assert clean["mechanics_passed"] is True
    dirty = evaluate_grammar("The team will recieve the report.")
    assert dirty["status"] == "checked"
    assert dirty["mechanics_passed"] is False


def test_over_limit_returns_unavailable_and_cap_hit_counter(monkeypatch):
    enable(monkeypatch, GRAMMAR_MAX_CHARS="10")
    result = evaluate_grammar("The team checks the valve every morning.")
    assert result["status"] == "unavailable"
    assert result["reason_code"] == "content_over_limit"
    assert result["findings"] == []
    assert result["mechanics_passed"] is False
    assert 'grammar_check_cap_hits_total{tool="plain-language-desk-rules",version="1.0.0"} 1' in metrics.render()


def test_misconfigured_timeout_returns_unavailable_without_raising(monkeypatch):
    enable(monkeypatch, GRAMMAR_TIMEOUT="not-a-number")
    with pytest.raises(GrammarConfigError) as excinfo:
        load_grammar_config()
    assert excinfo.value.reason_code == "misconfigured"
    result = evaluate_grammar("The team checks the valve.")
    assert result["status"] == "unavailable"
    assert result["reason_code"] == "misconfigured"
    assert result["findings"] == []
    assert result["mechanics_passed"] is False


def test_builtin_expected_version_and_digest_mismatches_are_unavailable(monkeypatch):
    enable(monkeypatch)
    monkeypatch.setenv("GRAMMAR_EXPECTED_VERSION", "9.9.9")
    result = evaluate_grammar("The team checks the valve.")
    assert result["status"] == "unavailable"
    assert result["reason_code"] == "version_mismatch"
    assert result["mechanics_passed"] is False
    assert result["findings"] == []
    monkeypatch.delenv("GRAMMAR_EXPECTED_VERSION")
    monkeypatch.setenv("GRAMMAR_EXPECTED_DIGEST", "sha256:deadbeef")
    result = evaluate_grammar("The team checks the valve.")
    assert result["status"] == "unavailable"
    assert result["reason_code"] == "digest_mismatch"
    monkeypatch.setenv("GRAMMAR_EXPECTED_VERSION", TOOL_VERSION)
    monkeypatch.setenv("GRAMMAR_EXPECTED_DIGEST", TOOL_DIGEST)
    result = evaluate_grammar("The team checks the valve.")
    assert result["status"] == "checked"
    assert result["mechanics_passed"] is True


def test_auto_fix_returns_fresh_candidate_without_mutating_input(monkeypatch):
    enable(monkeypatch)
    source = "Please recieve the the report. They was,ready now."
    allowed = ["Acme"]
    disabled = auto_fix_grammar(source, allowed_terms=allowed)
    assert disabled["candidate"] == source
    assert disabled["applied_fixes"] == []
    assert disabled["changed"] is False
    assert disabled["grammar"]["status"] == "checked"

    monkeypatch.setenv("GRAMMAR_AUTOFIX_ENABLED", "1")
    result = auto_fix_grammar(source, allowed_terms=allowed)
    assert source == "Please recieve the the report. They was,ready now."
    assert allowed == ["Acme"]
    assert result["changed"] is True
    assert result["candidate"] == "Please receive the report. They were, ready now."
    assert "recieve" in source and "receive" in result["candidate"]
    assert result["applied_rule_ids"] == sorted([
        "MISSPELLING", "REPEATED_WORD", "SUBJECT_VERB_WERE", "MISSING_SPACE_AFTER_PUNCTUATION",
    ])
    assert all({"rule_id", "start", "end", "replacement", "pass"} == set(fix) for fix in result["applied_fixes"])
    for forbidden in ("passed", "verified", "meaning_verified", "score"):
        assert forbidden not in result
    rechecked = evaluate_grammar(result["candidate"])
    assert rechecked["status"] == "checked"
    assert rechecked["mechanics_passed"] is True


def test_auto_fix_handles_overlapping_punctuation_fixes_across_passes(monkeypatch):
    enable(monkeypatch, GRAMMAR_AUTOFIX_ENABLED="1")
    source = "Send it ,now please."
    result = auto_fix_grammar(source)
    assert source == "Send it ,now please."
    assert result["candidate"] == "Send it, now please."
    assert result["applied_rule_ids"] == [
        "MISSING_SPACE_AFTER_PUNCTUATION", "SPACE_BEFORE_PUNCTUATION",
    ]
    assert {fix["pass"] for fix in result["applied_fixes"]} == {1, 2}
    assert evaluate_grammar(result["candidate"])["mechanics_passed"] is True


def test_sidecar_uses_only_prose_maps_offsets_and_reports_metadata(monkeypatch, make_stub):
    def handler(request, server):
        submitted = request["form"]["text"]
        uses = submitted.index("uses")
        receive = submitted.index("Recieve")
        return {
            "json": {
                "software": {"name": "LanguageTool", "version": "6.4"},
                "matches": [
                    {
                        "offset": uses, "length": 4, "message": "Possible typo",
                        "replacements": [{"value": "uses"}],
                        "rule": {"id": "GRAMMAR_TEST", "category": {"id": "TYPOS", "name": "Possible Typo"}, "issueType": "misspelling"},
                    },
                    {
                        "offset": receive, "length": 7, "message": "Use the verb form",
                        "replacements": [{"value": "Receive"}],
                        "rule": {"id": "VERB_FORM", "category": {"id": "GRAMMAR", "name": "Grammar"}, "issueType": "grammar"},
                    },
                ],
            },
            "headers": {"X-Tool-Digest": "sha256:sidecar1"},
        }

    stub = make_stub(handler)
    enable(
        monkeypatch, GRAMMAR_LANGUAGETOOL_URL=stub.base_url,
        GRAMMAR_EXPECTED_VERSION="6.4", GRAMMAR_EXPECTED_DIGEST="sha256:sidecar1",
    )
    text = (
        "The team uses the API.\n\n"
        "```python\nx = \"recieve teh\"\n```\n\n"
        "Recieve the report."
    )
    result = evaluate_grammar(text)
    assert len(stub.requests) == 1
    request = stub.requests[0]
    assert request["path"] == "/v2/check"
    assert request["form"]["language"] == "en-US"
    submitted = request["form"]["text"]
    assert submitted == "The team uses the API.\nRecieve the report."
    assert "x =" not in submitted and "```" not in submitted
    assert result["status"] == "checked"
    assert result["tool"] == "languagetool"
    assert result["version"] == "6.4"
    assert result["digest"] == "sha256:sidecar1"
    assert result["mechanics_passed"] is False
    assert len(result["findings"]) == 2
    first, second = result["findings"]
    assert first["start"] == text.index("uses")
    assert first["end"] == text.index("uses") + 4
    assert first["evidence"] == "uses"
    assert first["rule_id"] == "GRAMMAR_TEST"
    assert first["category"] == "spelling"
    assert first["replacement"] == "uses"
    assert first["line"] == 1
    assert first["column"] == text.index("uses") + 1
    second_start = text.index("Recieve")
    assert second["start"] == second_start
    assert second["end"] == second_start + 7
    assert second["evidence"] == "Recieve"
    assert second["rule_id"] == "VERB_FORM"
    assert second["category"] == "grammar"
    assert second["replacement"] == "Receive"
    assert second["line"] == 7
    assert second["column"] == 1
    assert set(first) == FINDING_KEYS and set(second) == FINDING_KEYS
    rendered = metrics.render()
    assert 'grammar_check_status_total{status="checked",tool="languagetool",version="6.4"} 1' in rendered

    whitelisted = evaluate_grammar(text, allowed_terms=["Recieve"])
    assert [finding["rule_id"] for finding in whitelisted["findings"]] == ["GRAMMAR_TEST"]


def test_sidecar_rejects_public_external_endpoints_and_allows_in_cluster(monkeypatch):
    enable(monkeypatch, GRAMMAR_LANGUAGETOOL_URL="https://api.languagetool.org",
           GRAMMAR_EXPECTED_VERSION="6.4", GRAMMAR_EXPECTED_DIGEST="sha256:sidecar1")
    result = evaluate_grammar("The team checks the valve.")
    assert result["status"] == "unavailable"
    assert result["reason_code"] == "external_endpoint_rejected"
    assert result["mechanics_passed"] is False
    assert result["findings"] == []
    assert 'status="unavailable"' in metrics.render()

    monkeypatch.setenv("GRAMMAR_LANGUAGETOOL_URL", "https://93.184.216.34:8081")
    result2 = evaluate_grammar("The team checks the valve.")
    assert result2["status"] == "unavailable"
    assert result2["reason_code"] == "external_endpoint_rejected"

    monkeypatch.setenv("GRAMMAR_LANGUAGETOOL_URL", "ftp://127.0.0.1:8081")
    result3 = evaluate_grammar("The team checks the valve.")
    assert result3["status"] == "unavailable"
    assert result3["reason_code"] == "invalid_endpoint"

    config = GrammarConfig(
        enabled=True, languagetool_url="http://languagetool.grammar.svc:8010",
        expected_version="6.4", expected_digest="sha256:sidecar1",
    )
    assert validate_grammar_config(config) == (
        "languagetool", "http://languagetool.grammar.svc:8010/v2/check"
    )
    assert validate_grammar_config(GrammarConfig(
        enabled=True, languagetool_url="http://10.2.3.4:8010",
        expected_version="6.4", expected_digest="sha256:sidecar1",
    )) == (
        "languagetool", "http://10.2.3.4:8010/v2/check"
    )
    spoof = GrammarConfig(
        enabled=True, languagetool_url="https://api.svc.attacker.example",
        expected_version="6.4", expected_digest="sha256:sidecar1",
    )
    with pytest.raises(GrammarConfigError) as excinfo:
        validate_grammar_config(spoof)
    assert excinfo.value.reason_code == "external_endpoint_rejected"
    with pytest.raises(GrammarConfigError) as excinfo:
        validate_grammar_config(GrammarConfig(enabled=True, languagetool_url="http://127.0.0.1:8010"))
    assert excinfo.value.reason_code == "misconfigured"


def test_sidecar_timeout_returns_unavailable_and_counts_timeout(monkeypatch, make_stub):
    stub = make_stub(lambda request, server: {"json": {"software": {"version": "6.4"}, "matches": []}, "delay": 0.6})
    enable(monkeypatch, GRAMMAR_LANGUAGETOOL_URL=stub.base_url, GRAMMAR_TIMEOUT="0.12",
           GRAMMAR_EXPECTED_VERSION="6.4", GRAMMAR_EXPECTED_DIGEST="sha256:sidecar1")
    started = time.monotonic()
    result = evaluate_grammar("The team checks the valve.")
    elapsed = time.monotonic() - started
    assert elapsed < 0.5
    assert result["status"] == "unavailable"
    assert result["reason_code"] == "timeout"
    assert result["findings"] == []
    assert result["mechanics_passed"] is False
    assert 'grammar_check_timeouts_total{tool="languagetool",version="unknown"} 1' in metrics.render()


def test_sidecar_missing_tool_and_bad_responses_are_unavailable(monkeypatch, make_stub):
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    closed_port = probe.getsockname()[1]
    probe.close()
    enable(monkeypatch, GRAMMAR_LANGUAGETOOL_URL=f"http://127.0.0.1:{closed_port}", GRAMMAR_TIMEOUT="0.5",
           GRAMMAR_EXPECTED_VERSION="6.4", GRAMMAR_EXPECTED_DIGEST="sha256:sidecar1")
    missing = evaluate_grammar("The team checks the valve.")
    assert missing["status"] == "unavailable"
    assert missing["reason_code"] == "endpoint_error"
    assert missing["mechanics_passed"] is False

    for response, reason in [
        ({"status": 500, "json": {"error": "boom"}}, "endpoint_error"),
        ({"status": 200, "raw": "not json"}, "invalid_response"),
        ({"status": 200, "json": {"software": {"version": "6.4"}, "matches": "bad"}}, "invalid_response"),
    ]:
        if isinstance(response, dict) and "json" in response and isinstance(response["json"], dict):
            response = {**response, "headers": {"X-Tool-Digest": "sha256:sidecar1"}}
        stub = make_stub(lambda request, server, response=response: response)
        monkeypatch.setenv("GRAMMAR_LANGUAGETOOL_URL", stub.base_url)
        result = evaluate_grammar("The team checks the valve.")
        assert result["status"] == "unavailable"
        assert result["reason_code"] == reason
        assert result["findings"] == []
        assert result["mechanics_passed"] is False


def test_sidecar_version_and_digest_mismatch_log_without_document_text(monkeypatch, make_stub, caplog):
    caplog.set_level(logging.INFO, logger="plain_language_desk.events")
    def handler(request, server):
        return {
            "json": {"software": {"name": "LanguageTool", "version": "6.4"}, "matches": []},
            "headers": {"X-Tool-Digest": "sha256:actual-digest"},
        }
    stub = make_stub(handler)
    enable(
        monkeypatch,
        GRAMMAR_LANGUAGETOOL_URL=stub.base_url,
        GRAMMAR_EXPECTED_VERSION="6.5",
        GRAMMAR_EXPECTED_DIGEST="sha256:expected-digest",
    )
    text = "ZebraQuartz uses the API."
    version_result = evaluate_grammar(text)
    assert version_result["status"] == "unavailable"
    assert version_result["reason_code"] == "version_mismatch"
    assert version_result["tool"] == "languagetool"
    assert version_result["version"] == "6.4"
    assert version_result["mechanics_passed"] is False
    assert "6.5" in caplog.text and "6.4" in caplog.text
    assert "ZebraQuartz" not in caplog.text

    monkeypatch.setenv("GRAMMAR_EXPECTED_VERSION", "6.4")
    monkeypatch.setenv("GRAMMAR_EXPECTED_DIGEST", "sha256:expected-digest")
    digest_result = evaluate_grammar(text)
    assert digest_result["status"] == "unavailable"
    assert digest_result["reason_code"] == "digest_mismatch"
    assert digest_result["digest"] == "sha256:actual-digest"
    assert digest_result["mechanics_passed"] is False
    assert "sha256:expected-digest" in caplog.text
    assert "ZebraQuartz" not in caplog.text


def test_utf16_offsets_convert_to_python_indices():
    assert grammar_module._utf16_to_index("a\U0001f600b", 0) == 0
    assert grammar_module._utf16_to_index("a\U0001f600b", 1) == 1
    assert grammar_module._utf16_to_index("a\U0001f600b", 3) == 2
    assert grammar_module._utf16_to_index("a\U0001f600b", 4) == 3
    with pytest.raises(ValueError):
        grammar_module._utf16_to_index("a\U0001f600b", 2)


def test_builtin_logs_counts_not_document_text(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="plain_language_desk.events")
    enable(monkeypatch)
    text = "ZebraQuartz will recieve the the report."
    result = evaluate_grammar(text)
    assert result["status"] == "checked"
    assert len(result["findings"]) == 2
    assert "ZebraQuartz" not in caplog.text
    assert "recieve" not in caplog.text
    assert "grammar_check" in caplog.text
