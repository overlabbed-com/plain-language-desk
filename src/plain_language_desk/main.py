"""FastAPI surface: versioned HTTP API, UI, health, metrics, and MCP mount."""

from __future__ import annotations

import hmac
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .errors import DeskError
from .mcp_surface import mcp
from .models import BatchScoreInput, ImproveInput, ScoreInput
from .runtime import (
    anonymous_allowed,
    check_rate_limit,
    configured_tokens,
    log_event,
    metrics,
    token_fingerprint,
)
from .ruleset import RulesetError
from .service import (
    batch_score_request,
    improve_request,
    list_rulesets_response,
    profile_detail_response,
    profiles_listing_response,
    readiness,
    ruleset_detail_response,
    score_request,
)

logger = logging.getLogger("plain_language_desk")
app = FastAPI(title="plain-language-desk", version=__version__)

OPEN_PATHS = {"/healthz", "/ping", "/readyz", "/", "/desk"}
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
STATIC_UI = Path(__file__).parent / "static" / "index.html"


def ui_enabled() -> bool:
    return os.environ.get("ENABLE_UI", "").strip().lower() in {"1", "true", "yes", "on"}


def _request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "req_unavailable")


def _error_response(status: int, code: str, message: str, request_id: str,
                    details: dict[str, Any] | None = None,
                    headers: dict[str, str] | None = None) -> JSONResponse:
    payload: dict[str, Any] = {"code": code, "message": message, "request_id": request_id}
    if details:
        payload["details"] = details
    return JSONResponse(status_code=status, content={"error": payload},
                        headers={"X-Request-ID": request_id, **(headers or {})})


@app.middleware("http")
async def gate(request: Request, call_next):
    started = time.monotonic()
    inbound = request.headers.get("x-request-id", "").strip()
    request_id = inbound if REQUEST_ID_RE.match(inbound) else "req_" + uuid.uuid4().hex
    request.state.request_id = request_id
    path = request.url.path
    is_open = path in OPEN_PATHS
    tokens = configured_tokens()
    caller = "ip:" + (request.client.host if request.client else "unknown")
    metrics.adjust_gauge("active_requests", 1)
    response = None
    try:
        if not is_open:
            auth_header = request.headers.get("authorization", "")
            if not tokens and not anonymous_allowed():
                metrics.inc("requests_total", labels={"route": path, "status": "503"})
                return _error_response(503, "auth_unconfigured",
                                       "Authentication is not configured. Set AUTH_TOKEN or ALLOW_ANONYMOUS=1.",
                                       request_id)
            if tokens:
                ok = False
                if auth_header.startswith("Bearer "):
                    supplied = auth_header[7:].strip()
                    for token in tokens:
                        if hmac.compare_digest(supplied.encode(), token.encode()):
                            ok = True
                            caller = "tok:" + token_fingerprint(token)
                            break
                if not ok:
                    metrics.inc("requests_total", labels={"route": path, "status": "401"})
                    metrics.inc("auth_failures_total")
                    log_event("auth_failed", request_id=request_id, route=path)
                    return _error_response(401, "unauthenticated", "Authentication is required.",
                                           request_id, headers={"WWW-Authenticate": "Bearer"})
            allowed, retry_after = check_rate_limit(caller)
            if not allowed:
                metrics.inc("rate_limit_rejections_total", labels={"surface": "http"})
                metrics.inc("requests_total", labels={"route": path, "status": "429"})
                return _error_response(429, "rate_limited",
                                       f"Rate limit exceeded. Retry after {retry_after} seconds.",
                                       request_id, details={"retry_after": retry_after},
                                       headers={"Retry-After": str(retry_after)})
        response = await call_next(request)
        return response
    finally:
        duration = time.monotonic() - started
        metrics.adjust_gauge("active_requests", -1)
        status = str(response.status_code) if response is not None else "500"
        route_obj = request.scope.get("route")
        route = getattr(route_obj, "path", path)
        metrics.inc("requests_total", labels={"route": route, "status": status})
        metrics.observe("request_duration_seconds", duration, labels={"route": route})
        log_event(
            "request_completed",
            request_id=request_id,
            method=request.method,
            route=route,
            status=int(status),
            duration_ms=round(duration * 1000, 1),
            ruleset=getattr(request.state, "ruleset", None),
        )
        if response is not None:
            response.headers["X-Request-ID"] = request_id
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("Referrer-Policy", "no-referrer")


@app.exception_handler(DeskError)
async def desk_error_handler(request: Request, exc: DeskError):
    headers = {}
    if exc.status_code == 429 and exc.details.get("retry_after"):
        headers["Retry-After"] = str(exc.details["retry_after"])
    if exc.status_code >= 500:
        logger.error("request failure code=%s request_id=%s", exc.code, _request_id(request))
    return _error_response(exc.status_code, exc.code, exc.message, _request_id(request),
                           exc.details or None, headers)


@app.exception_handler(RulesetError)
async def ruleset_error_handler(request: Request, exc: RulesetError):
    logger.error("ruleset failure request_id=%s type=%s detail=%s",
                 _request_id(request), type(exc).__name__, str(exc)[:300])
    return _error_response(503, "ruleset_unavailable", "The active ruleset could not be loaded.",
                           _request_id(request))


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    parts = []
    for item in exc.errors()[:10]:
        loc = ".".join(str(part) for part in item.get("loc", ()) if part != "body")
        parts.append(f"{loc}: {item.get('msg', 'invalid')}")
    return _error_response(422, "validation_error", "; ".join(parts) or "Invalid request.",
                           _request_id(request))


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException):
    mapping = {404: ("not_found", "The requested resource was not found."),
               405: ("method_not_allowed", "The method is not allowed for this path.")}
    code, message = mapping.get(exc.status_code, ("http_error", "The request could not be completed."))
    return _error_response(exc.status_code, code, message, _request_id(request))


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception):
    logger.error("unhandled error request_id=%s type=%s detail=%s",
                 _request_id(request), type(exc).__name__, str(exc)[:300])
    return _error_response(500, "internal_error", "The request could not be completed.",
                           _request_id(request))


@app.get("/healthz")
def healthz() -> dict[str, Any]:
    return {"ok": True}


@app.get("/ping")
def ping() -> dict[str, Any]:
    return {"ok": True}


@app.get("/readyz")
def readyz():
    ok, body = readiness()
    return JSONResponse(status_code=200 if ok else 503, content=body)


@app.get("/metrics")
def metrics_endpoint() -> PlainTextResponse:
    return PlainTextResponse(metrics.render(), media_type="text/plain; version=0.0.4")


@app.get("/v1/rulesets")
def rulesets_endpoint() -> dict[str, Any]:
    return list_rulesets_response()


@app.get("/v1/rulesets/{bundle_id}")
def ruleset_detail_endpoint(bundle_id: str) -> dict[str, Any]:
    return ruleset_detail_response(bundle_id)


@app.get("/v1/profiles")
def profiles_endpoint() -> dict[str, Any]:
    return profiles_listing_response()


@app.get("/v1/profiles/{profile_id}")
def profile_detail_endpoint(profile_id: str) -> dict[str, Any]:
    return profile_detail_response(profile_id)


@app.post("/v1/score")
async def score_v1(req: ScoreInput, request: Request) -> dict[str, Any]:
    result = await score_request(req, _request_id(request))
    request.state.ruleset = result.get("ruleset")
    return result


@app.post("/score")
async def score_legacy(req: ScoreInput, request: Request) -> dict[str, Any]:
    result = await score_request(req, _request_id(request))
    request.state.ruleset = result.get("ruleset")
    return result


@app.post("/v1/improve")
async def improve_v1(req: ImproveInput, request: Request) -> dict[str, Any]:
    result = await improve_request(req, _request_id(request))
    request.state.ruleset = result.get("ruleset")
    return result


@app.post("/improve")
async def improve_legacy(req: ImproveInput, request: Request) -> dict[str, Any]:
    result = await improve_request(req, _request_id(request))
    request.state.ruleset = result.get("ruleset")
    return result


@app.post("/v1/score/batch")
async def score_batch(req: BatchScoreInput, request: Request) -> dict[str, Any]:
    result = await batch_score_request(req, _request_id(request))
    request.state.ruleset = result["items"][0].get("ruleset") if result["items"] else None
    return result


def _ui_html() -> str:
    try:
        return STATIC_UI.read_text(encoding="utf-8")
    except OSError:
        return "<!doctype html><title>Plain-Language Desk</title><main><h1>Plain-Language Desk</h1></main>"


@app.get("/", response_class=HTMLResponse)
@app.get("/desk", response_class=HTMLResponse)
def desk_ui():
    if not ui_enabled():
        raise StarletteHTTPException(status_code=404, detail="The browser UI is disabled.")
    response = HTMLResponse(_ui_html())
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
        "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
    )
    response.headers["Cache-Control"] = "no-store"
    return response


# FastMCP owns the parent lifespan; mount last so API routes match first.
_mcp_asgi = mcp.streamable_http_app() if hasattr(mcp, "streamable_http_app") else mcp.http_app()
app.router.lifespan_context = _mcp_asgi.lifespan
app.mount("/", _mcp_asgi)
