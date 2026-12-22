"""R-32: opt-in domain profiles, default invariance, and audience presets."""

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


def test_profiles_are_listed_and_detail_is_available():
    resp = client.get("/v1/profiles")
    assert resp.status_code == 200, resp.text
    ids = {item["id"] for item in resp.json()["profiles"]}
    assert {"general", "security-incident", "technical-runbook", "policy"} <= ids
    detail = client.get("/v1/profiles/security-incident")
    assert detail.status_code == 200
    body = detail.json()
    assert body["id"] == "security-incident"
    assert body["version"] == "1.0.0"
    assert "ATT&CK" in body["acronym_allowlist"]
    assert "incident_responder" in body["audience_presets"]
    assert body["scoring_overrides"]["domain_identifiers"] is True


def test_default_score_is_unchanged_and_profile_adjusts_only_with_profile():
    base = client.post("/v1/score", json={"text": SECURITY_SAMPLE}).json()
    assert base["score"] == 73
    assert base["base_result"]["score"] == 73
    assert "profile" not in base
    base_rules = {item["rule"] for item in base["findings"]}
    assert "WS-03" in base_rules and "WS-08" in base_rules
    assert {"ATT", "CK"} <= {item["evidence"] for item in base["findings"] if item["rule"] == "WS-08"}

    adjusted = client.post("/v1/score", json={
        "text": SECURITY_SAMPLE, "profile": "security-incident", "audience_preset": "incident_responder",
    }).json()
    assert adjusted["score"] == 100
    assert adjusted["base_result"]["score"] == 73
    assert adjusted["base_result"]["findings"]
    assert [item for item in adjusted["findings"] if item["deduction"] > 0] == []
    assert not [item for item in adjusted["findings"] if item["rule"] == "WS-08"]
    assert adjusted["profile"]["id"] == "security-incident"
    assert adjusted["profile"]["version"] == "1.0.0"
    override_names = {item["name"] for item in adjusted["profile"]["overrides"]}
    assert {"domain_identifiers", "passive_ratio_thresholds"} <= override_names
    assert adjusted["audience_preset"]["id"] == "incident_responder"
    assert adjusted["audience_preset"]["version"] == "1.0.0"
    assert adjusted["result_hash"] != base["result_hash"]


def test_profile_and_preset_errors_are_typed():
    assert client.post("/v1/score", json={"text": SECURITY_SAMPLE, "profile": "nope"}).status_code == 404
    wrong = client.post("/v1/score", json={"text": SECURITY_SAMPLE, "profile": "security-incident@9.9.9"})
    assert wrong.status_code == 422
    assert wrong.json()["error"]["code"] == "profile_version_mismatch"
    mismatch = client.post("/v1/score", json={
        "text": SECURITY_SAMPLE, "profile": "security-incident", "ruleset": "iso-24495",
    })
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["code"] == "profile_ruleset_mismatch"
    bad_preset = client.post("/v1/score", json={"text": SECURITY_SAMPLE, "audience_preset": "martians"})
    assert bad_preset.status_code == 422
    assert bad_preset.json()["error"]["code"] == "unknown_audience_preset"


def test_audience_preset_without_profile_uses_general_presets():
    resp = client.post("/v1/score", json={"text": SECURITY_SAMPLE, "audience_preset": "security_executive"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["audience_preset"]["id"] == "security_executive"
    assert body["audience_preset"]["version"] == "1.0.0"
    assert "profile" not in body
    assert body["score"] == 73


def test_request_terms_are_rewrite_only_and_bad_shapes_are_422(monkeypatch):
    # /v1/score accepts the bounded inputs and leaves scoring untouched.
    plain = client.post("/v1/score", json={"text": SECURITY_SAMPLE}).json()
    with_terms = client.post("/v1/score", json={
        "text": SECURITY_SAMPLE, "protected_terms": ["CustomTerm"],
        "glossary": {"CustomTerm": "a product name"},
    })
    assert with_terms.status_code == 200, with_terms.text
    assert with_terms.json()["score"] == plain["score"]
    assert with_terms.json()["result_hash"] == plain["result_hash"]
    # Malformed/over-bound inputs fail validation before any model call.
    resp = client.post("/v1/improve", json={"text": SECURITY_SAMPLE, "protected_terms": [""]})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"
    resp = client.post("/v1/improve", json={"text": SECURITY_SAMPLE, "glossary": {"x": ""}})
    assert resp.status_code == 422
