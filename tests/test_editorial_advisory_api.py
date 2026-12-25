"""HTTP and MCP contracts for the opt-in editorial advisory block."""

from fastapi.testclient import TestClient
from fastmcp import Client

from plain_language_desk.main import app
from plain_language_desk.mcp_surface import mcp

client = TestClient(app, raise_server_exceptions=False)

CLEAN = ("The operator checks the valve before the team starts the pump. " * 6).strip()
ADVISORY_TEXT = CLEAN + " Let's dive in."
FAILING = "The operator shall inspect the valve very carefully before work starts. " * 10


def test_editorial_advisory_is_absent_by_default_and_present_when_requested():
    off = client.post("/v1/score", json={"text": ADVISORY_TEXT}).json()
    assert "editorial_advisory" not in off

    on = client.post("/v1/score", json={"text": ADVISORY_TEXT, "editorial_advisory": True}).json()
    block = on["editorial_advisory"]
    assert block["status"] == "checked"
    assert block["advisory"] is True
    assert block["rule_pack"] == "editorial-register"
    assert block["rule_pack_version"] == "1.0.0"
    assert block["notice"] == (
        "These findings point to possible formulaic wording. "
        "They do not show who or what wrote the text."
    )
    assert len(block["findings"]) == 1
    finding = block["findings"][0]
    assert finding["rule"] == "staged-opener"
    assert ADVISORY_TEXT[finding["start"]:finding["end"]] == finding["evidence"]
    assert finding["evidence"] == "Let's dive in"


def test_editorial_advisory_leaves_every_existing_score_field_unchanged():
    off = client.post("/v1/score", json={"text": ADVISORY_TEXT}).json()
    on = client.post("/v1/score", json={"text": ADVISORY_TEXT, "editorial_advisory": True}).json()
    assert "editorial_advisory" in on
    off.pop("request_id")
    on.pop("request_id")
    on.pop("editorial_advisory")
    assert on == off


def test_editorial_advisory_does_not_pass_a_failing_document():
    off = client.post("/v1/score", json={"text": FAILING}).json()
    on = client.post("/v1/score", json={"text": FAILING, "editorial_advisory": True}).json()
    assert on["editorial_advisory"]["findings"] == []
    assert on["passed"] is False
    assert on["score"] == off["score"]


def test_editorial_advisory_is_not_applicable_for_a_german_document():
    response = client.post(
        "/v1/score",
        json={
            "text": "Der Operator prüft das Ventil.",
            "language": "de",
            "language_override": True,
            "editorial_advisory": True,
        },
    )
    assert response.status_code == 200
    block = response.json()["editorial_advisory"]
    assert block["status"] == "not_applicable"
    assert block["reason_code"] == "language_unsupported"
    assert block["findings"] == []
    assert block["advisory"] is True
    assert block["rule_pack"] == "editorial-register"


def test_editorial_advisory_repeats_without_a_model_call(monkeypatch):
    from plain_language_desk.improve import OpenAICompatClient

    called = []

    def fail(cls):
        called.append(True)
        raise AssertionError("the advisory check must not construct a model client")

    monkeypatch.setattr(OpenAICompatClient, "from_env", classmethod(fail))
    first = client.post("/v1/score", json={"text": ADVISORY_TEXT, "editorial_advisory": True})
    second = client.post("/v1/score", json={"text": ADVISORY_TEXT, "editorial_advisory": True})
    assert first.status_code == second.status_code == 200
    assert first.json()["editorial_advisory"] == second.json()["editorial_advisory"]
    assert called == []


async def test_http_and_mcp_return_the_same_advisory_block():
    response = client.post(
        "/v1/score",
        json={"text": ADVISORY_TEXT, "editorial_advisory": True},
    ).json()
    async with Client(mcp) as mcp_client:
        result = await mcp_client.call_tool(
            "score_prose", {"text": ADVISORY_TEXT, "editorial_advisory": True}
        )
    assert result.data["editorial_advisory"] == response["editorial_advisory"]

    async with Client(mcp) as mcp_client:
        default = await mcp_client.call_tool("score_prose", {"text": ADVISORY_TEXT})
    assert "editorial_advisory" not in default.data
