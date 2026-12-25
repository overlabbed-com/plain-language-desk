"""Native MCP surface mirroring the HTTP service contract."""

from __future__ import annotations

from typing import Any

from fastmcp import FastMCP
from pydantic import ValidationError

from .errors import DeskError
from .models import ImproveInput, ScoreInput
from .runtime import check_rate_limit, metrics, token_fingerprint
from .service import improve_request, list_rulesets_response, score_request
from . import __version__

mcp = FastMCP("plain-language-desk")


def _caller_key() -> tuple[str, bool]:
    try:
        from fastmcp.server.dependencies import get_http_request
        request = get_http_request()
        auth = request.headers.get("authorization", "")
        if auth.startswith("Bearer "):
            return "tok:" + token_fingerprint(auth[7:].strip()), False
        host = request.client.host if request.client else "unknown"
        return "ip:" + host, False
    except Exception:
        # In-process MCP (tests or embedded use) shares the default local bucket.
        return "ip:testclient", True


def _check_limit() -> None:
    key, in_process = _caller_key()
    if not in_process:
        # HTTP MCP calls already passed the shared HTTP rate limiter.
        return
    allowed, retry_after = check_rate_limit(key)
    if not allowed:
        metrics.inc("rate_limit_rejections_total", labels={"surface": "mcp"})
        metrics.inc("mcp_requests_total", labels={"status": "rate_limited"})
        raise DeskError("rate_limited", f"Rate limit exceeded. Retry after {retry_after} seconds.",
                        429, {"retry_after": retry_after})


def _clean_validation(exc: ValidationError) -> DeskError:
    parts = []
    for item in exc.errors():
        loc = ".".join(str(part) for part in item.get("loc", ()))
        parts.append(f"{loc}: {item.get('msg', 'invalid')}")
    return DeskError("validation_error", "; ".join(parts), 422)


async def _run_tool(fn, *args) -> dict[str, Any]:
    try:
        _check_limit()
        result = await fn(*args)
        metrics.inc("mcp_requests_total", labels={"status": "ok"})
        return result
    except DeskError as exc:
        metrics.inc("mcp_requests_total", labels={"status": str(exc.status_code)})
        # MCP carries the stable code and safe message, never raw internals.
        raise ValueError(f"{exc.code}: {exc.message}") from None
    except Exception:
        metrics.inc("mcp_requests_total", labels={"status": "500"})
        raise ValueError("internal_error: The service could not complete the request.") from None


@mcp.tool
async def score_prose(
    text: str,
    ruleset: str | None = None,
    bar: int | None = None,
    language: str | None = None,
    document_id: str | None = None,
    language_override: bool = False,
    profile: str | None = None,
    audience_preset: str | None = None,
    editorial_advisory: bool = False,
) -> dict[str, Any]:
    """Grade one document against a ruleset. Deterministic and stateless."""
    try:
        model = ScoreInput(text=text, ruleset=ruleset, bar=bar, language=language,
                           document_id=document_id, language_override=language_override,
                           profile=profile, audience_preset=audience_preset,
                           editorial_advisory=editorial_advisory)
    except ValidationError as exc:
        raise ValueError(f"{_clean_validation(exc).code}: {_clean_validation(exc).message}") from None
    request_id = "mcp-" + __import__("uuid").uuid4().hex[:16]
    return await _run_tool(score_request, model, request_id)


@mcp.tool
async def improve_prose(
    text: str,
    mode: str = "full",
    audience: str = "",
    max_rounds: int | None = None,
    ruleset: str | None = None,
    bar: int | None = None,
    language: str | None = None,
    document_id: str | None = None,
    language_override: bool = False,
    protected_terms: list[str] | None = None,
    glossary: dict[str, str] | None = None,
    document_type: str = "general",
    force: bool = False,
    idempotency_key: str | None = None,
    profile: str | None = None,
    audience_preset: str | None = None,
    candidates: int = 1,
    ranking: bool = False,
    mechanics_policy: str = "advisory",
    editorial_advisory: bool = False,
) -> dict[str, Any]:
    """Rewrite prose with deterministic scoring and a meaning-preservation gate."""
    try:
        model = ImproveInput(
            text=text, mode=mode, audience=audience, max_rounds=max_rounds,
            ruleset=ruleset, bar=bar, language=language, document_id=document_id,
            language_override=language_override, protected_terms=protected_terms or [],
            glossary=glossary or {}, document_type=document_type, force=force,
            idempotency_key=idempotency_key, profile=profile, audience_preset=audience_preset,
            candidates=candidates, ranking=ranking, mechanics_policy=mechanics_policy,
            editorial_advisory=editorial_advisory,
        )
    except ValidationError as exc:
        clean = _clean_validation(exc)
        raise ValueError(f"{clean.code}: {clean.message}") from None
    request_id = "mcp-" + __import__("uuid").uuid4().hex[:16]
    return await _run_tool(improve_request, model, request_id)


@mcp.tool
async def list_rulesets() -> dict[str, Any]:
    """List installed rulesets, languages, defaults, and conformance scope."""
    async def _list() -> dict[str, Any]:
        return list_rulesets_response()
    return await _run_tool(_list)


__all__ = ["mcp", "score_prose", "improve_prose", "list_rulesets", "__version__"]
