"""Native MCP surface mirrors the HTTP validation and error contract."""

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from plain_language_desk.mcp_surface import mcp

CLEAN = ("The operator checks the valve before the team starts the pump. " * 6).strip()


async def test_tools_are_listed():
    async with Client(mcp) as client:
        tools = await client.list_tools()
    assert {t.name for t in tools} == {"score_prose", "improve_prose", "list_rulesets"}


async def test_score_prose_tool_returns_the_report():
    async with Client(mcp) as client:
        result = await client.call_tool("score_prose", {"text": CLEAN})
    data = result.data
    assert data["score"] >= 80
    assert data["passed"] is True
    assert data["ruleset"] == "faa-plain-language@1.0.0"
    assert "path" not in data
    assert data["conformance"]["limits"]


async def test_mcp_improve_reports_clean_error_without_env_names():
    with pytest.raises(ToolError) as exc_info:
        async with Client(mcp) as client:
            await client.call_tool("improve_prose", {"text": CLEAN})
    message = str(exc_info.value)
    assert "model_unconfigured" in message
    assert "INFERENCE_BASE_URL" not in message


async def test_mcp_rejects_out_of_range_rounds_instead_of_clamping():
    with pytest.raises(ToolError) as exc_info:
        async with Client(mcp) as client:
            await client.call_tool("improve_prose", {"text": CLEAN, "max_rounds": 9})
    assert "validation_error" in str(exc_info.value)


async def test_mcp_unsupported_language_is_a_clean_error():
    with pytest.raises(ToolError) as exc_info:
        async with Client(mcp) as client:
            await client.call_tool("score_prose", {"text": "这是一个很长的中文段落，用来测试非英语。" * 3})
    assert "unsupported_language" in str(exc_info.value)


async def test_mcp_lists_rulesets():
    async with Client(mcp) as client:
        result = await client.call_tool("list_rulesets", {})
    assert len(result.data["rulesets"]) == 4


async def test_mcp_rate_limit(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "2")
    async with Client(mcp) as client:
        await client.call_tool("score_prose", {"text": CLEAN})
        await client.call_tool("score_prose", {"text": CLEAN})
        with pytest.raises(ToolError) as exc_info:
            await client.call_tool("score_prose", {"text": CLEAN})
    assert "rate_limited" in str(exc_info.value)
