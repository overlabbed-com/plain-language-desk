"""Application service shared by HTTP and MCP transports."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import os
import statistics
import tempfile
import threading
import time
from collections import OrderedDict
from typing import Any

from . import __version__
from .errors import ConfigError, DeadlineError, DeskError, UpstreamError
from .improve import OpenAICompatClient, build_rewrite_user_prompt, improve_text
from .models import BatchScoreInput, ImproveInput, ScoreInput
from .ruleset import Ruleset, RulesetError, current, get_ruleset, list_bundles
from .scoring_engine import band_for, detect_language
from .scorer import score_text

logger = logging.getLogger(__name__)
_CACHE_LOCK = threading.Lock()
_IMPROVE_CACHE: "OrderedDict[str, tuple[float, dict[str, Any]]]" = OrderedDict()


def _log_failure(code: str, exc: Exception) -> None:
    logger.error("service failure code=%s type=%s detail=%s", code, type(exc).__name__, str(exc)[:300])


def _load_ruleset(ruleset_id: str | None) -> Ruleset:
    try:
        if ruleset_id:
            return get_ruleset(ruleset_id.strip())
        return current()
    except RulesetError as exc:
        _log_failure("ruleset_unavailable", exc)
        if ruleset_id and ("unknown ruleset" in str(exc) or "no ruleset.json" in str(exc)):
            raise DeskError("ruleset_not_found", "The requested ruleset does not exist.", 404) from exc
        raise ConfigError("ruleset_unavailable", "The active ruleset could not be loaded.") from exc


def _validate_language(text: str, rs: Ruleset, requested: str | None,
                       language_override: bool) -> str:
    target = rs.language
    if requested:
        requested = requested.strip().lower()
        if requested not in ("en", "de"):
            raise DeskError("unsupported_language", "The requested language is not supported.", 422,
                            {"language": requested, "supported": ["en", "de"]})
        if requested != rs.language and not language_override:
            raise DeskError("language_mismatch", "The requested language does not match the ruleset language.", 422,
                            {"requested": requested, "ruleset_language": rs.language})
        target = requested
    detected, _script = detect_language(text)
    if detected not in ("en", "de", "und"):
        raise DeskError("unsupported_language", "The document language is not supported by this service.", 422,
                        {"detected_language": detected, "supported": ["en", "de"]})
    if detected in ("en", "de") and detected != target and not language_override:
        raise DeskError("language_mismatch", "The document language does not match the selected ruleset.", 422,
                        {"detected_language": detected, "ruleset_language": target})
    return target


def _conformance(rs: Ruleset) -> dict[str, Any]:
    return {"ruleset": rs.ref, **rs.conformance_scope}


def _effective_rounds(override: int | None) -> int:
    if override is not None:
        if isinstance(override, bool) or not isinstance(override, int) or not 1 <= override <= 5:
            raise DeskError("validation_error", "max_rounds must be an integer from 1 through 5.", 422)
        return override
    raw = os.environ.get("MAX_ROUNDS", "3").strip()
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError("invalid_config", "MAX_ROUNDS is not an integer.") from exc
    if not 1 <= value <= 5:
        raise ConfigError("invalid_config", "MAX_ROUNDS must be from 1 through 5.")
    return value


def _effective_deadline() -> float:
    raw = os.environ.get("IMPROVE_DEADLINE", "90").strip()
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError("invalid_config", "IMPROVE_DEADLINE must be a positive number.") from exc
    if not 0 < value <= 600:
        raise ConfigError("invalid_config", "IMPROVE_DEADLINE must be between 0 and 600 seconds.")
    return value


def _normalize_findings(report: dict[str, Any], rs: Ruleset) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for finding in report.get("findings", []):
        item = dict(finding)
        meta = rs.catalog.get(item.get("rule", ""), {})
        item.setdefault("title", meta.get("title", item.get("rule", "")))
        item.setdefault("severity", "info")
        item.setdefault("citation", meta.get("citation", ""))
        if "suggestion" not in item:
            item["suggestion"] = meta.get("suggestion", "")
        item.setdefault("message", item.get("evidence", "")[:160])
        out.append(item)
    return out


async def score_request(data: ScoreInput, request_id: str) -> dict[str, Any]:
    rs = _load_ruleset(data.ruleset)
    bar = data.bar if data.bar is not None else rs.bar
    if not isinstance(bar, int) or not 1 <= bar <= 100:
        raise DeskError("validation_error", "bar must be an integer from 1 through 100.", 422)
    language = _validate_language(data.text, rs, data.language, data.language_override)
    try:
        report = await score_text(data.text, rs.scorer_path, bar=bar, language=language)
    except (ValueError, RuntimeError) as exc:
        _log_failure("scorer_failed", exc)
        raise ConfigError("scorer_failed", "The scoring engine failed.") from exc
    if report["version"] != rs.scorer:
        _log_failure("scorer_version_mismatch", RuntimeError("scorer version differs from bundle"))
        raise ConfigError("scorer_failed", "The scoring engine version does not match the ruleset.")
    findings = _normalize_findings(report, rs)
    score = report["score"]
    exempt = bool(report.get("exempt"))
    passed = None if exempt or score is None else bool(score >= bar)
    body: dict[str, Any] = {
        "request_id": request_id,
        "document_id": data.document_id,
        "ruleset": rs.ref,
        "ruleset_id": rs.id,
        "ruleset_version": rs.version,
        "version": report["version"],
        "scorer_version": report["version"],
        "language": language,
        "language_supported": True,
        "bar": bar,
        "base_bar": rs.base_bar,
        "score": score,
        "passed": passed,
        "band": band_for(score, bar),
        "exempt": exempt,
        "exempt_reason": report.get("exempt_reason"),
        "words": report.get("words"),
        "avg_sentence_words": report.get("avg_sentence_words"),
        "findings": findings,
        "excluded_regions": report.get("excluded_regions", []),
        "conformance": _conformance(rs),
        "integrity": rs.integrity,
    }
    canonical = json.dumps(
        {key: body[key] for key in ("score", "passed", "band", "exempt", "findings", "ruleset", "bar")},
        sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    body["result_hash"] = hashlib.sha256(canonical).hexdigest()[:24]
    return body


def _cache_config() -> tuple[bool, float, int]:
    enabled = os.environ.get("IMPROVE_CACHE_ENABLED", "") == "1"
    try:
        ttl = max(1.0, float(os.environ.get("IMPROVE_CACHE_TTL", "300")))
    except ValueError:
        ttl = 300.0
    try:
        size = max(1, min(256, int(os.environ.get("IMPROVE_CACHE_SIZE", "64"))))
    except ValueError:
        size = 64
    return enabled, ttl, size


def _cache_get(key: str) -> dict[str, Any] | None:
    enabled, ttl, _size = _cache_config()
    if not enabled:
        return None
    with _CACHE_LOCK:
        entry = _IMPROVE_CACHE.get(key)
        if not entry:
            return None
        stamp, body = entry
        if time.monotonic() - stamp > ttl:
            _IMPROVE_CACHE.pop(key, None)
            return None
        _IMPROVE_CACHE.move_to_end(key)
        return copy.deepcopy(body)


def _cache_put(key: str, body: dict[str, Any]) -> None:
    enabled, _ttl, size = _cache_config()
    if not enabled:
        return
    with _CACHE_LOCK:
        _IMPROVE_CACHE[key] = (time.monotonic(), copy.deepcopy(body))
        _IMPROVE_CACHE.move_to_end(key)
        while len(_IMPROVE_CACHE) > size:
            _IMPROVE_CACHE.popitem(last=False)


def clear_improve_cache() -> None:
    with _CACHE_LOCK:
        _IMPROVE_CACHE.clear()


async def improve_request(data: ImproveInput, request_id: str) -> dict[str, Any]:
    rs = _load_ruleset(data.ruleset)
    bar = data.bar if data.bar is not None else rs.bar
    if not isinstance(bar, int) or not 1 <= bar <= 100:
        raise DeskError("validation_error", "bar must be an integer from 1 through 100.", 422)
    language = _validate_language(data.text, rs, data.language, data.language_override)
    max_rounds = _effective_rounds(data.max_rounds)
    deadline = _effective_deadline()
    system_prompt = rs.prompt(data.mode)
    prompt_hash = hashlib.sha256(system_prompt.encode("utf-8")).hexdigest()[:16]
    fingerprint = hashlib.sha256(json.dumps({
        "text": data.text, "ruleset": rs.ref, "bar": bar, "mode": data.mode,
        "audience": data.audience, "max_rounds": max_rounds,
        "protected_terms": data.protected_terms, "glossary": data.glossary,
        "document_type": data.document_type, "force": data.force,
    }, sort_keys=True).encode("utf-8")).hexdigest()
    cache_key = f"{data.idempotency_key}:{fingerprint}" if data.idempotency_key else None
    if cache_key:
        cached = _cache_get(cache_key)
        if cached is not None:
            cached["request_id"] = request_id
            cached["document_id"] = data.document_id
            cached.setdefault("provenance", {})["cache_hit"] = True
            try:
                from .runtime import metrics
                metrics.inc("improve_cache_hits_total")
            except Exception:
                pass
            return cached
    try:
        client = OpenAICompatClient.from_env()
    except ValueError as exc:
        _log_failure("model_unconfigured", exc)
        raise ConfigError("model_unconfigured", "The inference endpoint is not configured.") from exc
    try:
        result = await asyncio.wait_for(
            improve_text(
                data.text,
                data.audience,
                max_rounds,
                data.mode,
                client,
                system_prompt,
                bar,
                rs.ref,
                rs.scorer_path,
                language=language,
                protected_terms=data.protected_terms,
                glossary=data.glossary,
                document_type=data.document_type,
                deadline_seconds=deadline,
                force=data.force,
            ),
            timeout=deadline + 2.0,
        )
    except asyncio.TimeoutError as exc:
        raise DeadlineError("the improve request exceeded its overall deadline") from exc
    except DeadlineError:
        raise
    except UpstreamError:
        raise
    except DeskError:
        raise
    except ValueError as exc:
        raise DeskError("validation_error", str(exc), 422) from exc
    except Exception as exc:
        _log_failure("improve_failed", exc)
        raise UpstreamError("The inference endpoint did not complete the rewrite.") from exc
    finally:
        try:
            await client.aclose()
        except Exception:
            pass
    result = dict(result)
    result.update({
        "request_id": request_id,
        "document_id": data.document_id,
        "ruleset": rs.ref,
        "ruleset_id": rs.id,
        "ruleset_version": rs.version,
        "bar": bar,
        "language": language,
        "language_supported": True,
        "conformance": _conformance(rs),
        "integrity": rs.integrity,
    })
    result["passed"] = bool(result.get("passed")) if result.get("passed") is not None else None
    provenance = dict(result.get("provenance") or {})
    provenance.update({
        "service_version": __version__,
        "ruleset_ref": rs.ref,
        "scorer_version": result.get("scorer_version"),
        "prompt_hash": prompt_hash,
        "request_id": request_id,
        "document_id": data.document_id,
        "cache_hit": False,
    })
    result["provenance"] = provenance
    if cache_key:
        _cache_put(cache_key, result)
        try:
            from .runtime import metrics
            metrics.inc("improve_cache_misses_total")
        except Exception:
            pass
    return result


def list_rulesets_response() -> dict[str, Any]:
    bundles = list_bundles()
    default_id = None
    try:
        default_id = current().id
    except RulesetError:
        pass
    return {"rulesets": bundles, "default": default_id}


def ruleset_detail_response(bundle_id: str) -> dict[str, Any]:
    try:
        return get_ruleset(bundle_id).as_dict()
    except RulesetError as exc:
        if "unknown ruleset" in str(exc) or "no ruleset.json" in str(exc):
            raise DeskError("ruleset_not_found", "The requested ruleset does not exist.", 404) from exc
        _log_failure("ruleset_unavailable", exc)
        raise ConfigError("ruleset_unavailable", "The ruleset could not be loaded.") from exc


async def batch_score_request(data: BatchScoreInput, request_id: str) -> dict[str, Any]:
    max_docs = 50
    try:
        max_docs = max(1, min(100, int(os.environ.get("BATCH_MAX_DOCUMENTS", "50"))))
    except ValueError:
        pass
    if len(data.documents) > max_docs:
        raise DeskError("validation_error", f"batch may contain at most {max_docs} documents", 422)
    items = []
    for index, document in enumerate(data.documents):
        inp = ScoreInput(
            text=document.text,
            document_id=document.document_id or f"doc-{index + 1}",
            ruleset=data.ruleset,
            bar=data.bar,
            language=data.language,
            language_override=document.language_override,
        )
        items.append(await score_request(inp, request_id))
    scored = [item for item in items if not item.get("exempt") and item.get("score") is not None]
    scores = [item["score"] for item in scored]
    median = statistics.median(scores) if scores else None
    worst = sorted(scored, key=lambda item: (item["score"], item["document_id"] or ""))[:5]
    return {
        "request_id": request_id,
        "count": len(items),
        "scored_count": len(scored),
        "exempt_count": len(items) - len(scored),
        "median": median,
        "below_bar_count": sum(1 for item in scored if not item.get("passed")),
        "worst_offenders": [
            {"document_id": item["document_id"], "score": item["score"], "band": item["band"]}
            for item in worst
        ],
        "items": items,
    }


def readiness() -> tuple[bool, dict[str, Any]]:
    checks: dict[str, dict[str, Any]] = {}
    rs = None
    try:
        rs = current()
        checks["ruleset"] = {"ok": True, "ref": rs.ref, "integrity": rs.integrity}
    except RulesetError as exc:
        _log_failure("ruleset_unavailable", exc)
        checks["ruleset"] = {"ok": False, "detail": "ruleset unavailable"}
    if rs is not None:
        scorer_ok = rs.scorer_path.is_file()
        checks["scorer"] = {"ok": scorer_ok, "version": rs.scorer,
                            "detail": "ok" if scorer_ok else "scorer script is missing"}
    else:
        checks["scorer"] = {"ok": False, "detail": "no ruleset loaded"}
    try:
        with tempfile.NamedTemporaryFile("w", delete=True, encoding="utf-8") as fh:
            fh.write("ok")
            fh.flush()
        checks["scratch"] = {"ok": True}
    except OSError:
        checks["scratch"] = {"ok": False, "detail": "writable scratch space unavailable"}
    from .runtime import anonymous_allowed, configured_tokens
    checks["auth"] = {"ok": bool(configured_tokens()) or anonymous_allowed(),
                      "detail": "configured" if bool(configured_tokens()) or anonymous_allowed() else "authentication is not configured"}
    allow_score_only = os.environ.get("ALLOW_SCORE_ONLY", "") == "1"
    try:
        OpenAICompatClient.from_env()
        checks["model"] = {"ok": True}
    except ValueError:
        if allow_score_only:
            checks["model"] = {"ok": True, "skipped": True, "detail": "ALLOW_SCORE_ONLY=1"}
        else:
            checks["model"] = {"ok": False, "detail": "inference endpoint is not configured or invalid"}
    ok = all(item.get("ok") for item in checks.values())
    body = {
        "ok": ok,
        "version": __version__,
        "build": os.environ.get("BUILD_SHA", "unknown"),
        "ruleset": rs.ref if rs else None,
        "checks": checks,
    }
    return ok, body
