"""Advisory sentence-pair semantic guard (R-33).

The guard is off by default. When enabled it compares aligned prose sentences
from the original and candidate documents in both directions with an
operator-configured NLI endpoint. It is advisory only: it never sets ``passed``
or ``meaning_verified`` and never raises to the caller on endpoint failures.
"""

from __future__ import annotations

import asyncio
import difflib
import ipaddress
import json
import math
import os
import re
import time
from dataclasses import dataclass, fields
from typing import Any, Mapping
from urllib.parse import urlparse

import httpx

from .runtime import log_event, metrics
from .scoring_engine import parse_document

SUPPORTED_LANGUAGES = ("en",)
CLEAN_DISPLAY_TEXT = "no contradiction found by this model"
ALIGNMENT_METHOD = "difflib.SequenceMatcher greedy one-to-one"
ALIGNMENT_THRESHOLD = 0.4
DIRECTIONS = ("original_to_candidate", "candidate_to_original")
_TOKEN_OVERHEAD = 3
_LABEL_BY_INT = {0: "entailment", 1: "neutral", 2: "contradiction"}
_LABEL_ALIASES = {
    "entailment": "entailment",
    "entail": "entailment",
    "entails": "entailment",
    "entailed": "entailment",
    "neutral": "neutral",
    "not_established": "neutral",
    "not_established_by_model": "neutral",
    "unknown": "neutral",
    "contradiction": "contradiction",
    "contradict": "contradiction",
    "contradicts": "contradiction",
    "contradicted": "contradiction",
}
_TOKEN_RE = re.compile(r"\S+")


class SemanticConfigError(ValueError):
    """Configuration problem that maps to an ``unavailable`` reason code."""

    def __init__(self, reason_code: str, message: str = ""):
        super().__init__(message or reason_code)
        self.reason_code = reason_code


@dataclass(frozen=True)
class SemanticGuardConfig:
    enabled: bool = False
    endpoint: str = ""
    model: str = ""
    revision: str = ""
    weight_hash: str = ""
    weight_license: str = ""
    owner: str = ""
    approval: str = ""
    no_retention: bool = False
    timeout: float = 10.0
    max_pairs: int = 200
    max_chars: int = 100_000
    max_pair_tokens: int = 512
    min_coverage: float = 1.0
    language: str = "en"
    api_key: str = ""


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_number(name: str, default: Any, cast: Any) -> Any:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return cast(raw)
    except ValueError as exc:
        raise SemanticConfigError("misconfigured", f"{name} must be numeric") from exc


def load_semantic_config() -> SemanticGuardConfig:
    """Build a config from SEMANTIC_* environment variables."""
    if not _env_bool("SEMANTIC_CHECK_ENABLED", False):
        return SemanticGuardConfig(enabled=False, model=os.environ.get("SEMANTIC_MODEL", "").strip())
    endpoint = (os.environ.get("SEMANTIC_ENDPOINT") or os.environ.get("SEMANTIC_BASE_URL") or "").strip()
    return SemanticGuardConfig(
        enabled=True,
        endpoint=endpoint,
        model=os.environ.get("SEMANTIC_MODEL", "").strip(),
        revision=os.environ.get("SEMANTIC_REVISION", "").strip(),
        weight_hash=os.environ.get("SEMANTIC_WEIGHT_HASH", "").strip(),
        weight_license=os.environ.get("SEMANTIC_WEIGHT_LICENSE", "").strip(),
        owner=os.environ.get("SEMANTIC_OWNER", "").strip(),
        approval=os.environ.get("SEMANTIC_APPROVAL", "").strip(),
        no_retention=_env_bool("SEMANTIC_NO_RETENTION", False),
        timeout=_env_number("SEMANTIC_TIMEOUT", 10.0, float),
        max_pairs=_env_number("SEMANTIC_MAX_PAIRS", 200, int),
        max_chars=_env_number("SEMANTIC_MAX_CHARS", 100_000, int),
        max_pair_tokens=_env_number("SEMANTIC_MAX_PAIR_TOKENS", 512, int),
        min_coverage=_env_number("SEMANTIC_MIN_COVERAGE", 1.0, float),
        language=os.environ.get("SEMANTIC_LANGUAGE", "en").strip().lower() or "en",
        api_key=os.environ.get("SEMANTIC_API_KEY", ""),
    )


def _resolve_config(config: Any) -> SemanticGuardConfig:
    if config is None:
        return load_semantic_config()
    if isinstance(config, SemanticGuardConfig):
        return config
    if isinstance(config, Mapping):
        known = {item.name for item in fields(SemanticGuardConfig)}
        try:
            return SemanticGuardConfig(**{key: value for key, value in config.items() if key in known})
        except TypeError as exc:
            raise SemanticConfigError("misconfigured", "invalid semantic guard config") from exc
    raise SemanticConfigError("misconfigured", "config must be a SemanticGuardConfig, mapping, or None")


def _parse_endpoint(endpoint: str) -> tuple[Any, str, Any]:
    if not endpoint:
        raise SemanticConfigError("misconfigured", "semantic guard endpoint is required")
    parsed = urlparse(endpoint)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname:
        raise SemanticConfigError("invalid_endpoint", "semantic guard endpoint must be an http or https URL")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise SemanticConfigError("invalid_endpoint", "semantic guard endpoint must not carry credentials, query, or fragment")
    host = parsed.hostname.lower().rstrip(".")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and ip.is_unspecified:
        raise SemanticConfigError("invalid_endpoint", "semantic guard endpoint host is not routable")
    return parsed, host, ip


def _host_scope(host: str, ip: Any) -> str:
    if host == "localhost" or (ip is not None and ip.is_loopback):
        return "local"
    if ip is not None:
        return "in_cluster" if (ip.is_private or ip.is_link_local) else "external"
    if host.endswith(".svc") or host.endswith(".svc.cluster.local") or "." not in host:
        return "in_cluster"
    return "external"


def endpoint_scope(endpoint: str) -> str:
    """Return ``local``, ``in_cluster``, or ``external`` for an endpoint URL."""
    _parsed, host, ip = _parse_endpoint(endpoint)
    return _host_scope(host, ip)


def validate_semantic_config(config: SemanticGuardConfig) -> tuple[str, str]:
    """Validate config and return ``(endpoint_scope, request_url)``."""
    if not config.enabled:
        raise SemanticConfigError("disabled", "semantic guard is disabled")
    parsed, host, ip = _parse_endpoint(str(config.endpoint or "").strip())
    required = ("model", "revision", "weight_hash", "weight_license", "owner")
    missing = [name for name in required if not str(getattr(config, name, "") or "").strip()]
    if missing:
        raise SemanticConfigError("misconfigured", f"missing semantic guard config: {', '.join(missing)}")
    if not _is_number(config.timeout) or not 0.05 <= float(config.timeout) <= 120.0:
        raise SemanticConfigError("misconfigured", "semantic guard timeout is out of bounds")
    if not _is_int(config.max_pairs) or not 1 <= int(config.max_pairs) <= 1000:
        raise SemanticConfigError("misconfigured", "semantic guard max_pairs is out of bounds")
    if not _is_int(config.max_chars) or not 1 <= int(config.max_chars) <= 1_000_000:
        raise SemanticConfigError("misconfigured", "semantic guard max_chars is out of bounds")
    if not _is_int(config.max_pair_tokens) or not 1 <= int(config.max_pair_tokens) <= 100_000:
        raise SemanticConfigError("misconfigured", "semantic guard max_pair_tokens is out of bounds")
    if not _is_number(config.min_coverage) or not 0.0 <= float(config.min_coverage) <= 1.0:
        raise SemanticConfigError("misconfigured", "semantic guard min_coverage is out of bounds")
    if str(config.language or "").lower() not in SUPPORTED_LANGUAGES:
        raise SemanticConfigError("unsupported_language", "semantic guard supports English only")
    scope = _host_scope(host, ip)
    if parsed.scheme == "http" and scope != "local" and os.environ.get("ALLOW_INSECURE_INFERENCE", "") != "1":
        raise SemanticConfigError("insecure_endpoint", "plain HTTP is allowed only for loopback or with ALLOW_INSECURE_INFERENCE=1")
    if scope == "external":
        if not str(config.approval or "").strip():
            raise SemanticConfigError("external_approval_required", "external semantic endpoint requires documented operator approval")
        if not bool(config.no_retention):
            raise SemanticConfigError("external_no_retention_required", "external semantic endpoint requires no-retention terms")
    if parsed.path in ("", "/"):
        request_url = str(config.endpoint).strip().rstrip("/") + "/nli"
    else:
        request_url = str(config.endpoint).strip()
    return scope, request_url


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _normalize_for_similarity(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text.casefold())).strip()


def align_sentences(
    original_sentences: list[str],
    candidate_sentences: list[str],
    *,
    threshold: float = ALIGNMENT_THRESHOLD,
) -> list[tuple[int, int]]:
    """Deterministically align sentences one-to-one by text similarity."""
    candidates: list[tuple[float, int, int]] = []
    normalized_candidate = [_normalize_for_similarity(item) for item in candidate_sentences]
    for i, original in enumerate(original_sentences):
        left = _normalize_for_similarity(original)
        for j, right in enumerate(normalized_candidate):
            if not left and not right:
                ratio = 1.0
            elif not left or not right:
                ratio = 0.0
            else:
                ratio = difflib.SequenceMatcher(None, left, right).ratio()
            if ratio >= threshold:
                candidates.append((-ratio, i, j))
    candidates.sort()
    used_original: set[int] = set()
    used_candidate: set[int] = set()
    pairs: list[tuple[int, int]] = []
    for _negative, i, j in candidates:
        if i in used_original or j in used_candidate:
            continue
        used_original.add(i)
        used_candidate.add(j)
        pairs.append((i, j))
    pairs.sort()
    return pairs


def estimate_tokens(text: str) -> int:
    """Conservative token estimate without a model-specific tokenizer."""
    return max(len(_TOKEN_RE.findall(text)), math.ceil(len(text) / 4))


def normalize_label(value: Any) -> str | None:
    """Map common NLI label spellings and integer ids to canonical labels."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return _LABEL_BY_INT.get(value)
    if isinstance(value, str):
        raw = value.strip()
        if raw in ("0", "1", "2"):
            return _LABEL_BY_INT[int(raw)]
        lowered = raw.casefold()
        compact = re.sub(r"[\s\-]+", "_", lowered)
        if compact in _LABEL_ALIASES:
            return _LABEL_ALIASES[compact]
        match = re.fullmatch(r"label[_:]?([012])", compact)
        if match:
            return _LABEL_BY_INT[int(match.group(1))]
    return None


def _extract_response_items(data: Any, expected: int) -> list[Any]:
    if isinstance(data, list):
        return data
    if isinstance(data, Mapping):
        for key in ("results", "pairs", "outputs", "predictions"):
            value = data.get(key)
            if isinstance(value, list):
                return value
        labels = data.get("labels")
        if isinstance(labels, list):
            scores = data.get("scores")
            if isinstance(scores, list) and len(scores) == len(labels):
                return [{"label": label, "score": score} for label, score in zip(labels, scores)]
            return labels
        if "label" in data and expected == 1:
            return [data]
    raise ValueError("unrecognized NLI response shape")


def _parse_nli_response(data: Any, expected: int) -> list[tuple[str, float | None]]:
    items = _extract_response_items(data, expected)
    if len(items) != expected:
        raise ValueError("NLI response item count mismatch")
    parsed: list[tuple[str, float | None]] = []
    for item in items:
        if isinstance(item, Mapping):
            raw_label = item.get("label", item.get("prediction", item.get("class")))
            raw_score = item.get("score", item.get("probability", item.get("confidence")))
        else:
            raw_label = item
            raw_score = None
        label = normalize_label(raw_label)
        if label is None:
            raise ValueError("unrecognized NLI label")
        score: float | None = None
        if _is_number(raw_score):
            score = float(raw_score)
        parsed.append((label, score))
    return parsed


def _direction_result(direction: str, label: str, score: float | None) -> dict[str, Any]:
    verdict = {"entailment": "entailed", "neutral": "not_established", "contradiction": "contradicted"}[label]
    return {"direction": direction, "label": label, "verdict": verdict, "score": score}


def _span_record(sentence: Any) -> dict[str, int]:
    return {"start": sentence.start, "end": sentence.end, "line": sentence.line, "column": sentence.column}


def _pair_entry(original: Any, candidate: Any, i: int, j: int, config: SemanticGuardConfig) -> dict[str, Any]:
    return {
        "original_index": i,
        "candidate_index": j,
        "source_span": _span_record(original),
        "candidate_span": _span_record(candidate),
        "status": "unassessed",
        "verdict": "unassessed",
        "flagged": False,
        "reason": None,
        "forward": None,
        "reverse": None,
        "model": config.model,
        "revision": config.revision,
    }


def _empty_block(status: str, reason_code: str) -> dict[str, Any]:
    return {
        "status": status,
        "advisory": True,
        "reason_code": reason_code,
        "pairs_checked": 0,
        "flagged": 0,
        "unassessed": 0,
        "sentence_coverage": 0.0,
    }


def _emit_log(
    status: str,
    reason_code: str,
    model: str,
    started: float,
    *,
    pairs_checked: int = 0,
    flagged: int = 0,
    unassessed: int = 0,
    total_sentences: int = 0,
    endpoint_scope_value: str | None = None,
) -> None:
    model_label = model.strip() or "unset"
    metrics.inc("semantic_guard_status_total", labels={"status": status, "model": model_label})
    if status == "advisory":
        if pairs_checked:
            metrics.inc("semantic_guard_pairs_checked_total", pairs_checked, labels={"model": model_label})
        if flagged:
            metrics.inc("semantic_guard_flagged_total", flagged, labels={"model": model_label})
        if unassessed:
            metrics.inc("semantic_guard_unassessed_total", unassessed, labels={"model": model_label})
    fields: dict[str, Any] = {
        "status": status,
        "reason_code": reason_code,
        "model": model_label,
        "pairs_checked": pairs_checked,
        "flagged": flagged,
        "unassessed": unassessed,
        "total_sentences": total_sentences,
        "duration_ms": round((time.monotonic() - started) * 1000, 2),
    }
    if endpoint_scope_value:
        fields["endpoint_scope"] = endpoint_scope_value
    log_event("semantic_guard", **fields)


def _not_checked(reason_code: str, model: str, started: float) -> dict[str, Any]:
    _emit_log("not_checked", reason_code, model, started)
    return _empty_block("not_checked", reason_code)


def _unavailable(
    reason_code: str,
    model: str,
    started: float,
    *,
    endpoint_scope_value: str | None = None,
) -> dict[str, Any]:
    _emit_log("unavailable", reason_code, model, started, endpoint_scope_value=endpoint_scope_value)
    return _empty_block("unavailable", reason_code)


async def _post_nli(url: str, payload: dict[str, Any], config: SemanticGuardConfig) -> tuple[int, bytes]:
    headers = {"Content-Type": "application/json"}
    if config.api_key.strip():
        headers["Authorization"] = f"Bearer {config.api_key.strip()}"
    timeout = httpx.Timeout(float(config.timeout))
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(url, json=payload, headers=headers)
        return response.status_code, response.content


async def check_semantic_equivalence(original: str, candidate: str, *, config: Any = None) -> dict[str, Any]:
    """Return the advisory ``semantic_equivalence`` block for two documents."""
    started = time.monotonic()
    try:
        cfg = _resolve_config(config)
    except SemanticConfigError as exc:
        return _unavailable(exc.reason_code, "unset", started)
    model_label = cfg.model.strip() or "unset"
    if not cfg.enabled:
        return _not_checked("disabled", model_label, started)
    try:
        scope, request_url = validate_semantic_config(cfg)
    except SemanticConfigError as exc:
        return _unavailable(exc.reason_code, model_label, started)

    if not isinstance(original, str) or not isinstance(candidate, str):
        return _unavailable("misconfigured", model_label, started, endpoint_scope_value=scope)
    if len(original) + len(candidate) > int(cfg.max_chars):
        metrics.inc("semantic_guard_cap_hits_total", labels={"model": model_label, "cap": "content"})
        return _unavailable("content_over_limit", model_label, started, endpoint_scope_value=scope)

    original_doc = parse_document(original)
    candidate_doc = parse_document(candidate)
    original_sentences = original_doc.sentences
    candidate_sentences = candidate_doc.sentences
    total_sentences = len(original_sentences) + len(candidate_sentences)
    if total_sentences == 0:
        return _not_checked("no_prose_sentences", model_label, started)

    aligned = align_sentences([item.text for item in original_sentences], [item.text for item in candidate_sentences])
    kept = aligned[: int(cfg.max_pairs)]
    dropped = aligned[int(cfg.max_pairs):]
    if dropped:
        metrics.inc("semantic_guard_cap_hits_total", labels={"model": model_label, "cap": "pairs"})

    matched_original = {i for i, _j in aligned}
    matched_candidate = {j for _i, j in aligned}
    unassessed = (
        len(original_sentences) - len(matched_original)
        + len(candidate_sentences) - len(matched_candidate)
    )
    entries: list[dict[str, Any]] = []
    eligible: list[tuple[dict[str, Any], int, int]] = []
    for i, j in kept:
        entry = _pair_entry(original_sentences[i], candidate_sentences[j], i, j, cfg)
        pair_tokens = (
            estimate_tokens(original_sentences[i].text)
            + estimate_tokens(candidate_sentences[j].text)
            + _TOKEN_OVERHEAD
        )
        if pair_tokens > int(cfg.max_pair_tokens):
            entry["reason"] = "over_token_limit"
            unassessed += 2
        else:
            eligible.append((entry, i, j))
        entries.append(entry)
    for i, j in dropped:
        entry = _pair_entry(original_sentences[i], candidate_sentences[j], i, j, cfg)
        entry["reason"] = "pair_cap"
        unassessed += 2
        entries.append(entry)

    pairs_checked = 0
    flagged_count = 0
    if eligible:
        request_pairs: list[dict[str, str]] = []
        for _entry, i, j in eligible:
            original_text = original_sentences[i].text
            candidate_text = candidate_sentences[j].text
            request_pairs.append({"premise": original_text, "hypothesis": candidate_text})
            request_pairs.append({"premise": candidate_text, "hypothesis": original_text})
        payload = {"model": cfg.model, "pairs": request_pairs}
        try:
            status_code, body = await asyncio.wait_for(_post_nli(request_url, payload, cfg), timeout=float(cfg.timeout))
        except (httpx.TimeoutException, asyncio.TimeoutError):
            metrics.inc("semantic_guard_timeouts_total", labels={"model": model_label})
            return _unavailable("timeout", model_label, started, endpoint_scope_value=scope)
        except httpx.HTTPError:
            return _unavailable("endpoint_error", model_label, started, endpoint_scope_value=scope)
        except Exception:
            return _unavailable("endpoint_error", model_label, started, endpoint_scope_value=scope)
        if status_code < 200 or status_code >= 300:
            return _unavailable("endpoint_error", model_label, started, endpoint_scope_value=scope)
        try:
            decoded = json.loads(body.decode("utf-8"))
            parsed = _parse_nli_response(decoded, expected=2 * len(eligible))
        except (ValueError, UnicodeDecodeError):
            return _unavailable("invalid_response", model_label, started, endpoint_scope_value=scope)
        for index, (entry, _i, _j) in enumerate(eligible):
            forward_label, forward_score = parsed[2 * index]
            reverse_label, reverse_score = parsed[2 * index + 1]
            entry["forward"] = _direction_result(DIRECTIONS[0], forward_label, forward_score)
            entry["reverse"] = _direction_result(DIRECTIONS[1], reverse_label, reverse_score)
            flagged = forward_label == "contradiction" or reverse_label == "contradiction"
            if flagged:
                verdict = "contradicted"
            elif forward_label == "entailment" and reverse_label == "entailment":
                verdict = "entailed"
            else:
                verdict = "not_established"
            entry["status"] = "assessed"
            entry["verdict"] = verdict
            entry["flagged"] = flagged
            pairs_checked += 1
            if flagged:
                flagged_count += 1

    raw_coverage = (2 * pairs_checked) / total_sentences
    coverage = round(raw_coverage, 4)
    clean_summary_allowed = (
        flagged_count == 0
        and pairs_checked > 0
        and raw_coverage >= float(cfg.min_coverage)
    )
    if flagged_count:
        reason_code = "contradiction_flagged"
    elif pairs_checked == 0 or raw_coverage < float(cfg.min_coverage):
        reason_code = "coverage_below_floor"
    else:
        reason_code = "no_contradiction_found"
    block: dict[str, Any] = {
        "status": "advisory",
        "advisory": True,
        "reason_code": reason_code,
        "model": cfg.model,
        "revision": cfg.revision,
        "weight_hash": cfg.weight_hash,
        "weight_license": cfg.weight_license,
        "owner": cfg.owner,
        "endpoint_scope": scope,
        "alignment_method": ALIGNMENT_METHOD,
        "pairs_checked": pairs_checked,
        "flagged": flagged_count,
        "unassessed": unassessed,
        "total_sentences": total_sentences,
        "sentence_coverage": coverage,
        "min_coverage": float(cfg.min_coverage),
        "clean_summary_allowed": clean_summary_allowed,
        "display_text": CLEAN_DISPLAY_TEXT if clean_summary_allowed else None,
        "per_pair": entries,
    }
    _emit_log(
        "advisory",
        reason_code,
        model_label,
        started,
        pairs_checked=pairs_checked,
        flagged=flagged_count,
        unassessed=unassessed,
        total_sentences=total_sentences,
        endpoint_scope_value=scope,
    )
    return block


__all__ = [
    "SemanticConfigError",
    "SemanticGuardConfig",
    "align_sentences",
    "check_semantic_equivalence",
    "endpoint_scope",
    "estimate_tokens",
    "load_semantic_config",
    "normalize_label",
    "validate_semantic_config",
]
