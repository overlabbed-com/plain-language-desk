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
from .editorial_advisory import build_block as build_editorial_advisory_block
from .improve import (
    OpenAICompatClient,
    build_rewrite_user_prompt,
    build_system_instruction,
    improve_text,
)
from .models import BatchScoreInput, ImproveInput, ScoreInput
from .ruleset import Ruleset, RulesetError, current, get_ruleset, list_bundles
from .scoring_engine import EngineConfig, band_for, detect_language, score_text_engine
from .scorer import score_text
from .verification import build_verification, normalize_preservation, not_checked_semantics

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


def _get_profile_or_error(name: str) -> dict[str, Any]:
    try:
        from .profiles import ProfileError, get_profile
    except ImportError as exc:
        raise ConfigError("profile_unavailable", "Domain profiles are not installed.") from exc
    try:
        profile = get_profile(name)
        return profile.as_dict() if hasattr(profile, "as_dict") else profile
    except ProfileError as exc:
        code = str(getattr(exc, "code", "") or "")
        text = str(exc).lower()
        if code == "profile_not_found" or "unknown" in text or "not found" in text:
            raise DeskError("profile_not_found", "The requested profile does not exist.", 404) from exc
        if code == "profile_version_mismatch" or "version" in text:
            raise DeskError("profile_version_mismatch", "The requested profile version does not match.", 422) from exc
        raise ConfigError("profile_unavailable", "The profile could not be loaded.") from exc


def _resolve_profile_and_ruleset(data: ScoreInput) -> tuple[Ruleset, dict[str, Any] | None]:
    profile = _get_profile_or_error(data.profile) if data.profile else None
    ruleset_id = data.ruleset
    if profile is not None:
        base = str(profile.get("base_ruleset") or "").strip()
        if base and ruleset_id and ruleset_id.strip() != base:
            raise DeskError("profile_ruleset_mismatch", "The profile does not support the requested ruleset.", 422,
                            {"profile": profile.get("ref"), "base_ruleset": base})
        ruleset_id = ruleset_id or base or None
    return _load_ruleset(ruleset_id), profile


def _profile_engine_config(profile: dict[str, Any] | None, rs: Ruleset) -> dict[str, Any] | None:
    if not profile:
        return None
    overrides = profile.get("scoring_overrides") or {}
    terms = (
        set(profile.get("approved_terms") or [])
        | set(profile.get("acronym_allowlist") or [])
        | set(overrides.get("acronym_allowlist") or [])
    )
    domain_ids = bool(overrides.get("domain_identifiers", False))
    raw_thresholds = overrides.get("passive_ratio_thresholds") or (0.10, 0.25)
    try:
        thresholds = (float(raw_thresholds[0]), float(raw_thresholds[1]))
    except (TypeError, ValueError, IndexError) as exc:
        raise ConfigError("profile_unavailable", "The profile has invalid scoring thresholds.") from exc
    if not 0 <= thresholds[0] < thresholds[1] <= 1:
        raise ConfigError("profile_unavailable", "The profile has invalid scoring thresholds.")
    if not terms and not domain_ids and thresholds == (0.10, 0.25):
        return None
    return {
        "bundle_id": rs.id,
        "version": rs.scorer,
        "language": rs.language,
        "exempt_below_words": rs.exempt_below_words,
        "acronym_whitelist": sorted(str(term) for term in terms),
        "domain_identifiers": domain_ids,
        "passive_ratio_thresholds": thresholds,
    }


def _profile_block(profile: dict[str, Any] | None) -> dict[str, Any] | None:
    if not profile:
        return None
    overrides = profile.get("scoring_overrides") or {}
    reason = overrides.get("reason", "")
    meta = []
    existing = profile.get("overrides")
    if isinstance(existing, list) and existing:
        for item in existing:
            if isinstance(item, dict):
                meta.append({
                    "name": item.get("key") or item.get("name"),
                    "value": item.get("value"),
                    "reason": item.get("reason", reason),
                })
    else:
        for key, value in overrides.items():
            if key == "reason":
                continue
            meta.append({"name": key, "value": value, "reason": reason})
    return {
        "id": profile.get("id"),
        "version": profile.get("version"),
        "ref": profile.get("ref") or f"{profile.get('id')}@{profile.get('version')}",
        "base_ruleset": profile.get("base_ruleset"),
        "overrides": meta,
        "genre_checklist": profile.get("genre_checklist") or [],
        "prompt_guidance": profile.get("prompt_guidance") or "",
    }


def _audience_selection(profile: dict[str, Any] | None, preset_id: str | None, audience: str) -> dict[str, Any]:
    presets = (profile or {}).get("audience_presets") or {}
    if preset_id:
        if not presets and profile is None:
            try:
                presets = _get_profile_or_error("general").get("audience_presets") or {}
            except DeskError:
                presets = {}
        if preset_id not in presets:
            raise DeskError("unknown_audience_preset", "The requested audience preset does not exist.", 422,
                            {"audience_preset": preset_id})
        preset = presets[preset_id]
        if isinstance(preset, dict):
            return {"id": preset_id, "version": preset.get("version"), "text": str(preset.get("text") or "")}
        return {"id": preset_id, "version": None, "text": str(preset)}
    if audience.strip():
        return {"id": "custom", "version": None, "text": audience.strip()}
    return {"id": "default", "version": None, "text": ""}


def _profile_adjusted_report(text: str, rs: Ruleset, bar: int, language: str,
                             profile_config: dict[str, Any]) -> dict[str, Any]:
    thresholds = profile_config.get("passive_ratio_thresholds", (0.10, 0.25))
    cfg = EngineConfig(
        bundle_id=str(profile_config["bundle_id"]),
        version=str(profile_config["version"]),
        language=str(profile_config.get("language", rs.language)),
        bar=bar,
        exempt_below_words=int(profile_config.get("exempt_below_words", rs.exempt_below_words)),
        acronym_whitelist=frozenset(profile_config.get("acronym_whitelist", [])),
        domain_identifiers=bool(profile_config.get("domain_identifiers", False)),
        passive_ratio_thresholds=(float(thresholds[0]), float(thresholds[1])),
    )
    report = score_text_engine(text, cfg)
    if report["version"] != rs.scorer:
        raise ConfigError("scorer_failed", "The scoring engine version does not match the ruleset.")
    findings = _normalize_findings(report, rs)
    score = report["score"]
    exempt = bool(report.get("exempt"))
    return {
        "score": score,
        "passed": None if exempt or score is None else bool(score >= bar),
        "band": band_for(score, bar),
        "exempt": exempt,
        "exempt_reason": report.get("exempt_reason"),
        "words": report.get("doc_words"),
        "avg_sentence_words": report.get("avg_sentence_words"),
        "findings": findings,
        "excluded_regions": report.get("excluded_regions", []),
    }


def _scoring_fields(body: dict[str, Any]) -> dict[str, Any]:
    keys = ("score", "bar", "band", "passed", "exempt", "exempt_reason", "words",
            "avg_sentence_words", "findings", "excluded_regions")
    return {key: copy.deepcopy(body.get(key)) for key in keys}


async def score_request(data: ScoreInput, request_id: str) -> dict[str, Any]:
    rs, profile = _resolve_profile_and_ruleset(data)
    bar = data.bar if data.bar is not None else rs.bar
    if not isinstance(bar, int) or not 1 <= bar <= 100:
        raise DeskError("validation_error", "bar must be an integer from 1 through 100.", 422)
    language = _validate_language(data.text, rs, data.language, data.language_override)
    audience = _audience_selection(profile, data.audience_preset, "") if (profile or data.audience_preset) else None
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
    base_result = _scoring_fields(body)
    base_result.update({
        "bar": bar,
        "ruleset": rs.ref,
        "conformance": _conformance(rs),
    })
    profile_config = _profile_engine_config(profile, rs)
    if profile_config is not None:
        adjusted = _profile_adjusted_report(data.text, rs, bar, language, profile_config)
        for key in ("score", "passed", "band", "exempt", "exempt_reason", "words",
                    "avg_sentence_words", "findings", "excluded_regions"):
            body[key] = adjusted[key]
    body["base_result"] = base_result
    if profile is not None:
        body["profile"] = _profile_block(profile)
    if audience is not None:
        body["audience_preset"] = audience
    canonical = json.dumps(
        {key: body[key] for key in ("score", "passed", "band", "exempt", "findings", "ruleset", "bar")},
        sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    body["result_hash"] = hashlib.sha256(canonical).hexdigest()[:24]
    if data.editorial_advisory:
        body["editorial_advisory"] = build_editorial_advisory_block(data.text, language)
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


def _ranking_client_from_env() -> OpenAICompatClient | None:
    base = os.environ.get("RANKING_BASE_URL", "").strip()
    model = os.environ.get("RANKING_MODEL", "").strip()
    if not base or not model:
        return None
    try:
        timeout = min(30.0, float(os.environ.get("RANKING_TIMEOUT", "10")))
    except ValueError:
        timeout = 10.0
    try:
        return OpenAICompatClient(base, model, api_key=os.environ.get("RANKING_API_KEY", ""),
                                  timeout=timeout, max_retries=1)
    except ValueError:
        return None


async def improve_request(data: ImproveInput, request_id: str) -> dict[str, Any]:
    rs, profile = _resolve_profile_and_ruleset(data)
    bar = data.bar if data.bar is not None else rs.bar
    if not isinstance(bar, int) or not 1 <= bar <= 100:
        raise DeskError("validation_error", "bar must be an integer from 1 through 100.", 422)
    language = _validate_language(data.text, rs, data.language, data.language_override)
    audience_info = _audience_selection(profile, data.audience_preset, data.audience)
    profile_config = _profile_engine_config(profile, rs)
    profile_terms = [
        term for term in ((profile or {}).get("approved_terms") or [])
        if isinstance(term, str) and term and term in data.text
    ]
    protected_terms = list(data.protected_terms)
    for term in profile_terms:
        if term not in protected_terms:
            protected_terms.append(term)
    allowed_terms = sorted(set(
        [term for term in ((profile or {}).get("approved_terms") or []) if isinstance(term, str)]
        + list(data.glossary.keys()) + protected_terms
    ))
    max_rounds = _effective_rounds(data.max_rounds)
    deadline = _effective_deadline()
    system_prompt = rs.prompt(data.mode)
    prompt_hash = hashlib.sha256(
        build_system_instruction(system_prompt).encode("utf-8")
    ).hexdigest()[:16]
    fingerprint = hashlib.sha256(json.dumps({
        "text": data.text, "ruleset": rs.ref, "bar": bar, "mode": data.mode,
        "audience": data.audience, "max_rounds": max_rounds,
        "audience_preset": data.audience_preset, "profile": (profile or {}).get("ref"),
        "candidates": data.candidates, "ranking": data.ranking,
        "mechanics_policy": data.mechanics_policy,
        "editorial_advisory": data.editorial_advisory,
        "semantic_enabled": os.environ.get("SEMANTIC_CHECK_ENABLED", "") + os.environ.get("SEMANTIC_ENDPOINT", "") + os.environ.get("SEMANTIC_MODEL", ""),
        "semantic_config": [
            os.environ.get("SEMANTIC_ENDPOINT", ""), os.environ.get("SEMANTIC_MODEL", ""),
            os.environ.get("SEMANTIC_REVISION", ""), os.environ.get("SEMANTIC_MIN_COVERAGE", ""),
            os.environ.get("SEMANTIC_MAX_PAIR_TOKENS", ""), os.environ.get("SEMANTIC_LANGUAGE", ""),
        ],
        "grammar_enabled": os.environ.get("GRAMMAR_CHECK_ENABLED", ""),
        "grammar_auto_fix": os.environ.get("GRAMMAR_AUTOFIX_ENABLED", ""),
        "grammar_config": [
            os.environ.get("GRAMMAR_LANGUAGETOOL_URL", ""), os.environ.get("GRAMMAR_TIMEOUT", ""),
            os.environ.get("GRAMMAR_EXPECTED_VERSION", ""), os.environ.get("GRAMMAR_EXPECTED_DIGEST", ""),
        ],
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
    ranking_client = _ranking_client_from_env() if data.ranking else None
    request_deadline_at = time.monotonic() + deadline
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
                protected_terms=protected_terms,
                glossary=data.glossary,
                document_type=data.document_type,
                deadline_seconds=deadline,
                force=data.force,
                audience_preset=audience_info["text"] if audience_info["id"] not in ("custom", "default") else "",
                profile_guidance=str((profile or {}).get("prompt_guidance") or ""),
                candidates=data.candidates,
                rank=data.ranking,
                ranking_client=ranking_client,
                ranking_model=os.environ.get("RANKING_MODEL") or getattr(ranking_client, "model", None),
                ranking_revision=os.environ.get("RANKING_REVISION") or None,
                mechanics_gate=(data.mechanics_policy == "mechanics_passed"),
                allowed_terms=allowed_terms,
                score_config=profile_config,
            ),
            timeout=max(0.05, request_deadline_at - time.monotonic()),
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
        if ranking_client is not None:
            try:
                await ranking_client.aclose()
            except Exception:
                pass
    result = dict(result)
    if profile_config is not None:
        remaining = request_deadline_at - time.monotonic()
        try:
            if remaining <= 0:
                raise asyncio.TimeoutError
            base_report = await asyncio.wait_for(
                score_text(data.text, rs.scorer_path, bar=bar, language=language),
                timeout=remaining,
            )
            base_score = base_report["score"]
            base_exempt = bool(base_report.get("exempt"))
            base_findings = _normalize_findings(base_report, rs)
            base_exempt_reason = base_report.get("exempt_reason")
        except Exception:
            base_score = result.get("original_score")
            base_exempt = base_score is None
            base_findings = result.get("findings_original", [])
            base_exempt_reason = result.get("exempt_reason")
        base_result = {
            "score": base_score,
            "bar": bar,
            "band": band_for(base_score, bar),
            "passed": None if base_exempt or base_score is None else bool(base_score >= bar),
            "findings": base_findings,
            "exempt": base_exempt,
            "exempt_reason": base_exempt_reason,
        }
    else:
        original_score = result.get("original_score")
        base_result = {
            "score": original_score,
            "bar": bar,
            "band": band_for(original_score, bar),
            "passed": None if original_score is None else bool(original_score >= bar),
            "findings": result.get("findings_original", []),
            "exempt": bool(result.get("band") == "exempt"),
            "exempt_reason": result.get("exempt_reason"),
        }
    try:
        remaining = request_deadline_at - time.monotonic()
        if remaining <= 0:
            raise asyncio.TimeoutError
        from dataclasses import replace
        from .semantic import check_semantic_equivalence, load_semantic_config
        semantic_config = load_semantic_config()
        if semantic_config.enabled:
            semantic_config = replace(semantic_config, timeout=max(0.05, min(semantic_config.timeout, remaining)))
        semantic_block = await asyncio.wait_for(
            check_semantic_equivalence(data.text, result.get("text") or data.text, config=semantic_config),
            timeout=remaining,
        )
    except asyncio.TimeoutError:
        semantic_block = {
            "status": "unavailable", "advisory": True, "reason_code": "deadline_exceeded",
            "pairs_checked": 0, "flagged": 0, "unassessed": 0, "sentence_coverage": 0.0,
        }
    except Exception:
        semantic_block = {
            "status": "unavailable", "advisory": True, "reason_code": "guard_error",
            "pairs_checked": 0, "flagged": 0, "unassessed": 0, "sentence_coverage": 0.0,
        }
    try:
        remaining = request_deadline_at - time.monotonic()
        if remaining <= 0:
            raise asyncio.TimeoutError
        from .grammar import evaluate_grammar
        grammar_block = await asyncio.wait_for(
            asyncio.to_thread(evaluate_grammar, result.get("text") or data.text, allowed_terms=allowed_terms),
            timeout=remaining,
        )
    except asyncio.TimeoutError:
        grammar_block = {
            "status": "unavailable", "tool": None, "version": None, "digest": None,
            "findings": [], "reason_code": "deadline_exceeded",
        }
    except Exception:
        grammar_block = {
            "status": "unavailable", "tool": None, "version": None, "digest": None,
            "findings": [], "reason_code": "check_failed",
        }
    if grammar_block.get("status") == "checked":
        mechanics_passed = len(grammar_block.get("findings") or []) == 0
    else:
        mechanics_passed = None
    grammar_block["mechanics_passed"] = mechanics_passed
    exempt = bool(result.get("exempt")) and (result.get("preservation") or {}).get("status") == "not_applicable"
    normalized_preservation = normalize_preservation(result.get("preservation"), exempt=exempt)
    result["preservation"] = normalized_preservation
    result["verification"] = build_verification(normalized_preservation, semantic_block, exempt=exempt)
    result["semantic_equivalence"] = semantic_block
    result["grammar"] = grammar_block
    result["mechanics_passed"] = mechanics_passed
    result["meaning_verified"] = False
    if data.mechanics_policy == "mechanics_passed" and mechanics_passed is not True and result.get("passed") is not None:
        result["passed"] = False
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
        "base_result": base_result,
        "audience_preset": audience_info,
    })
    if profile is not None:
        result["profile"] = _profile_block(profile)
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
        "profile": (profile or {}).get("ref"),
        "audience_preset": audience_info["id"],
        "candidates_requested": data.candidates,
        "mechanics_policy": data.mechanics_policy,
        "grammar_tool": grammar_block.get("tool"),
        "grammar_status": grammar_block.get("status"),
        "semantic_guard_status": semantic_block.get("status"),
    })
    result["provenance"] = provenance
    if data.editorial_advisory:
        result["editorial_advisory"] = build_editorial_advisory_block(
            result.get("text") or data.text, language
        )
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


def profiles_listing_response() -> dict[str, Any]:
    try:
        from .profiles import ProfileError, list_profiles
    except ImportError as exc:
        raise ConfigError("profile_unavailable", "Domain profiles are not installed.") from exc
    try:
        profiles = list_profiles()
    except ProfileError as exc:
        _log_failure("profile_unavailable", exc)
        raise ConfigError("profile_unavailable", "The domain profiles could not be loaded.") from exc
    if isinstance(profiles, dict) and "profiles" in profiles:
        return profiles
    return {"profiles": list(profiles)}


def profile_detail_response(profile_id: str) -> dict[str, Any]:
    profile = _get_profile_or_error(profile_id)
    return {"profile": profile, **_profile_fields(profile)}


def _profile_fields(profile: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": profile.get("id"),
        "version": profile.get("version"),
        "ref": profile.get("ref") or f"{profile.get('id')}@{profile.get('version')}",
        "base_ruleset": profile.get("base_ruleset"),
        "audience_presets": profile.get("audience_presets") or {},
        "approved_terms": profile.get("approved_terms") or [],
        "acronym_allowlist": profile.get("acronym_allowlist") or [],
        "genre_checklist": profile.get("genre_checklist") or [],
        "prompt_guidance": profile.get("prompt_guidance") or "",
        "scoring_overrides": profile.get("scoring_overrides") or {},
    }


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
