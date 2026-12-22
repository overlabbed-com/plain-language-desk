"""Offline replay evaluation runner for the public authoritative corpus (R-30/R-31).

The runner never touches runtime service state.  Replay mode uses no network and
no model calls: it validates the corpus manifest, hashes, labels, rubrics, and
test freeze; runs both the checked-out production scoring/preservation code and
a pinned baseline copy on identical items; compares results to human-adjudicated
labels; applies the pre-registered thresholds; and writes deterministic JSON and
Markdown reports.  Any integrity, freeze, agreement, canary, reference-weakening,
or gate failure makes the run exit non-zero (fail closed).
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import hashlib
import importlib
import importlib.util
import json
import math
import os
import random
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

EVALS_DIR = Path(__file__).resolve().parents[2] / "evals"
DEFAULT_CORPUS_ROOT = EVALS_DIR / "corpus"
DEFAULT_MANIFEST = DEFAULT_CORPUS_ROOT / "manifest.json"
DEFAULT_CONFIG = EVALS_DIR / "thresholds.json"
REFERENCE_DIR = EVALS_DIR / "reference"
REFERENCE_BASELINE = REFERENCE_DIR / "baseline"
REFERENCE_META = REFERENCE_DIR / "reference.json"
RUBRIC_VERSION = "plain-language-eval-v1"
GENRES = (
    "incident_update",
    "security_briefing",
    "technical_runbook",
    "architecture_reference",
    "readme_api_doc",
    "plain_language_guidance",
)
AUTHORITY_ROLES = ("clean_positive", "domain_reference", "defect_base", "rubric_reference", "simplification_pair")
SPLITS = ("calibration", "dev", "test")
RIGHTS_TIERS = ("snapshot", "link_only")
BUNDLES = ("faa-plain-language", "iso-24495", "asd-ste100", "din-8581")
PRIMARY_RULESET = "faa-plain-language"
CRITICAL_MUTATIONS = ("meaning_change", "fact_drop", "obligation_change")
REQUIRED_SNAPSHOT_FIELDS = (
    "id", "title", "publisher", "source_url", "source_version", "retrieved_at", "license", "license_url",
    "attribution", "rights_tier", "licensed_scope", "content_sha256", "normalized_sha256",
    "transform_version", "transform_sha256", "language", "genre", "audience", "authority_role", "split",
    "labels_path", "labels_sha256", "label_status", "mutation_parent", "mutation_type", "snapshot_path",
)
HEX64 = re.compile(r"^[0-9a-f]{64}$")
SAFE_REL = re.compile(r"^[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")
LINK_ONLY_FORBIDDEN = (
    "labels_path", "labels_sha256", "snapshot_path", "normalized_path", "normalized_sha256",
    "transform_version", "transform_sha256", "mutation_parent", "mutation_type", "quotes", "quote",
    "claims", "material_claims", "expected_findings", "expected_by_ruleset", "expected_criteria", "ratings",
)
NON_DERIVATIVE_MARKERS = ("NC", "ND", "NONCOMMERCIAL", "NO-DERIVATIVES", "NO DERIVATIVES", "ALL RIGHTS RESERVED", "PROPRIETARY")
DERIVATIVE_MARKERS = ("CC BY", "CC0", "MIT", "APACHE", "BSD", "PSF", "PUBLIC DOMAIN", "ROYALTY-FREE", "CC-BY", "CC0")


# ---------------------------------------------------------------------------
# Small deterministic helpers


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _canonical_bytes(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _canonical_hash(obj: Any) -> str:
    return _sha256_bytes(_canonical_bytes(obj))


def _round(value: float | None, digits: int = 6) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _safe_under(root: Path, relative: str) -> Path | None:
    if not isinstance(relative, str) or not relative or not SAFE_REL.match(relative):
        return None
    candidate = (root / relative).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        return None
    return candidate


def _utc_timestamp_valid(value: Any) -> bool:
    if not isinstance(value, str) or "T" not in value:
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() == timezone.utc.utcoffset(parsed)


def _http_url(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(("http://", "https://")) and " " not in value and len(value) > 10


def _derivative_license_allowed(license_name: str) -> bool:
    up = (license_name or "").upper()
    if any(marker in up for marker in NON_DERIVATIVE_MARKERS):
        return False
    return any(marker in up for marker in DERIVATIVE_MARKERS)


def _word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9'/-]+", text or ""))


def wilson_interval(numerator: int | float, denominator: int | float, z: float = 1.959963984540054) -> list[float | None]:
    """Wilson score interval for a single proportion (scaled to numerator units when needed)."""
    if not denominator or denominator <= 0:
        return [None, None]
    p = float(numerator) / float(denominator)
    n = float(denominator)
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(max(0.0, p * (1.0 - p) / n + z * z / (4.0 * n * n))) / denom
    return [_round(max(0.0, centre - half)), _round(min(1.0, centre + half))]


def _proportion(numerator: int, denominator: int, *, scale: float = 1.0) -> dict[str, Any]:
    if denominator <= 0:
        return {"numerator": numerator, "denominator": denominator, "rate": None, "ci95": [None, None]}
    rate = numerator / denominator
    ci = wilson_interval(numerator, denominator)
    if scale != 1.0:
        return {
            "numerator": numerator,
            "denominator": denominator,
            "rate": _round(rate * scale),
            "ci95": [_round(ci[0] * scale) if ci[0] is not None else None,
                     _round(ci[1] * scale) if ci[1] is not None else None],
            "ci_method": "wilson_on_finding_word_proportion_scaled",
        }
    return {"numerator": numerator, "denominator": denominator, "rate": _round(rate), "ci95": ci}


# ---------------------------------------------------------------------------
# Krippendorff's alpha (nominal / ordinal) with deterministic bootstrap CI


def krippendorff_alpha(units: list[tuple[Any, Any]], level: str = "nominal") -> float | None:
    pairs = [(a, b) for a, b in units if a is not None and b is not None]
    if len(pairs) < 2:
        return None
    values = sorted({v for pair in pairs for v in pair})
    if len(values) < 2:
        return 1.0
    idx = {v: i for i, v in enumerate(values)}
    k = len(values)
    o = [[0.0] * k for _ in range(k)]
    for a, b in pairs:
        ia, ib = idx[a], idx[b]
        if ia == ib:
            o[ia][ia] += 2.0
        else:
            o[ia][ib] += 1.0
            o[ib][ia] += 1.0
    n = [sum(row) for row in o]
    total = sum(n)
    if total < 2:
        return None
    if level == "ordinal":
        delta = [[0.0] * k for _ in range(k)]
        for c in range(k):
            for d in range(k):
                lo, hi = (c, d) if c <= d else (d, c)
                s = sum(n[lo:hi + 1]) - (n[lo] + n[hi]) / 2.0
                delta[c][d] = s * s
    else:
        delta = [[0.0 if c == d else 1.0 for d in range(k)] for c in range(k)]
    observed = sum(o[c][d] * delta[c][d] for c in range(k) for d in range(k)) / total
    expected = sum(n[c] * n[d] * delta[c][d] for c in range(k) for d in range(k)) / (total * (total - 1))
    if expected == 0:
        return 1.0 if observed == 0 else 0.0
    return 1.0 - observed / expected


def alpha_with_ci(units: list[tuple[Any, Any]], level: str, *, resamples: int = 1000, seed: int = 20261221) -> dict[str, Any]:
    value = krippendorff_alpha(units, level)
    if value is None:
        return {"value": None, "ci95": [None, None], "n_units": len(units), "level": level}
    rng = random.Random(seed)
    n = len(units)
    samples: list[float] = []
    if n > 0:
        for _ in range(max(1, resamples)):
            resampled = [units[rng.randrange(n)] for _ in range(n)]
            val = krippendorff_alpha(resampled, level)
            if val is not None:
                samples.append(val)
    if samples:
        samples.sort()
        lo = samples[int(0.025 * (len(samples) - 1))]
        hi = samples[int(0.975 * (len(samples) - 1))]
    else:
        lo = hi = value
    return {"value": _round(value), "ci95": [_round(lo), _round(hi)], "n_units": n, "level": level,
            "bootstrap_resamples": max(1, resamples), "bootstrap_seed": seed}


# ---------------------------------------------------------------------------
# Transform loading and normalization


def _load_transform_module(corpus_root: Path) -> Any:
    path = corpus_root / "transform.py"
    if not path.is_file():
        raise FileNotFoundError(f"corpus transform module missing: {path}")
    spec = importlib.util.spec_from_file_location("plain_language_desk_corpus_transform", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_reference_modules() -> tuple[Any, Any, dict[str, Any]]:
    meta = _load_json(REFERENCE_META)
    files = meta.get("files", {})
    for name, info in files.items():
        path = REFERENCE_BASELINE / name
        if not path.is_file():
            raise FileNotFoundError(f"reference baseline file missing: {name}")
        if _sha256_file(path) != info.get("sha256"):
            raise RuntimeError(f"reference baseline hash mismatch: {name}")
    init_path = REFERENCE_BASELINE / "__init__.py"
    pkg_name = "pld_reference_baseline_" + str(meta.get("reference_commit", ""))[:8]
    if pkg_name in sys.modules:
        del sys.modules[pkg_name]
    spec = importlib.util.spec_from_file_location(pkg_name, init_path, submodule_search_locations=[str(REFERENCE_BASELINE)])
    pkg = importlib.util.module_from_spec(spec)
    sys.modules[pkg_name] = pkg
    spec.loader.exec_module(pkg)
    scoring = importlib.import_module(pkg_name + ".scoring_engine")
    preservation = importlib.import_module(pkg_name + ".preservation")
    return scoring, preservation, meta


# ---------------------------------------------------------------------------
# Attributions and freeze helpers


def generate_attributions(manifest: dict[str, Any]) -> str:
    lines = [
        "# Corpus attributions",
        "",
        "Generated from `manifest.json`; do not edit by hand. Every snapshot and link-only record must carry attribution, a licence name, and a licence URL.",
        "",
        f"Corpus version: `{manifest.get('corpus_version', '')}`",
        "",
    ]
    for item in manifest.get("items", []):
        if not isinstance(item, dict):
            continue
        lines.append(f"## `{item.get('id', '')}` — {item.get('title', '')}")
        lines.append("")
        lines.append(f"- Publisher: {item.get('publisher', '')}")
        lines.append(f"- Rights tier: `{item.get('rights_tier', '')}`")
        lines.append(f"- Licence: {item.get('license', '')} ({item.get('license_url', '')})")
        lines.append(f"- Attribution: {item.get('attribution', '')}")
        if item.get("licensed_scope"):
            lines.append(f"- Licensed scope: {item['licensed_scope']}")
        lines.append(f"- Source: {item.get('source_url', '')} at {item.get('source_version', '')}")
        if item.get("mutation_parent"):
            lines.append(f"- Derived fixture parent: `{item['mutation_parent']}` (mutation type: `{item.get('mutation_type')}`)")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def compute_test_freeze(manifest: dict[str, Any], corpus_root: Path, config_path: Path, *,
                        freeze_version: int = 1, invalidated_baselines: list[str] | None = None,
                        rotation_generation: int = 1, frozen_at: str | None = None) -> dict[str, Any]:
    items = manifest.get("items", [])
    test_items = sorted((i for i in items if i.get("rights_tier") == "snapshot" and i.get("split") == "test"), key=lambda x: x["id"])
    test_label_hashes: dict[str, str] = {}
    for item in test_items:
        rel = item.get("labels_path")
        if rel:
            p = corpus_root / rel
            if p.is_file():
                test_label_hashes[rel] = _sha256_file(p)
    rubric_hashes = {str(p.relative_to(corpus_root)): _sha256_file(p)
                     for p in sorted((corpus_root / "rubrics").glob("*.json"))}
    canaries = sorted((i for i in items if i.get("mutation_type") in ("canary_good", "canary_bad")), key=lambda x: x["id"])
    return {
        "schema_version": "1.0",
        "freeze_version": freeze_version,
        "corpus_version": manifest.get("corpus_version"),
        "test_item_count": len(test_items),
        "test_item_ids": [i["id"] for i in test_items],
        "test_manifest_slice_sha256": _canonical_hash(test_items),
        "test_label_hashes": test_label_hashes,
        "rubric_hashes": rubric_hashes,
        "gate_config_sha256": _sha256_file(config_path),
        "gate_config_path": "thresholds.json",
        "attributions_sha256": _sha256_file(corpus_root / "ATTRIBUTIONS.md") if (corpus_root / "ATTRIBUTIONS.md").is_file() else None,
        "canary_hashes": {i["id"]: i.get("content_sha256") for i in canaries},
        "frozen_at": frozen_at or "2026-12-22T00:00:00Z",
        "invalidated_baselines": invalidated_baselines or [],
        "rotation_generation": rotation_generation,
    }


# ---------------------------------------------------------------------------
# Validation


class _Validation:
    def __init__(self) -> None:
        self.errors: list[dict[str, Any]] = []
        self.warnings: list[dict[str, Any]] = []
        self.item_errors: dict[str, list[dict[str, Any]]] = {}

    def error(self, code: str, message: str, *, item: str | None = None, **extra: Any) -> None:
        entry = {"code": code, "message": message, **extra}
        self.errors.append(entry)
        if item is not None:
            self.item_errors.setdefault(item, []).append(entry)

    def warn(self, code: str, message: str, *, item: str | None = None, **extra: Any) -> None:
        self.warnings.append({"code": code, "message": message, **extra})


def _validate_config(config: Any, v: _Validation) -> bool:
    if not isinstance(config, dict):
        v.error("config_invalid", "thresholds config must be a JSON object")
        return False
    before = len(v.errors)
    for key in ("schema_version", "owner", "derivation_rationale", "floors", "ceilings", "slices", "stopping_rules"):
        if key not in config:
            v.error("config_missing_field", f"gate config missing required field: {key}")
    if not isinstance(config.get("schema_version"), str) or not config.get("schema_version"):
        v.error("config_invalid", "gate config schema_version must be a non-empty string")
    if not isinstance(config.get("owner"), str) or not config.get("owner", "").strip():
        v.error("config_owner_missing", "gate config must name an owner role")
    if not isinstance(config.get("derivation_rationale"), str) or len(config.get("derivation_rationale", "").strip()) < 20:
        v.error("config_rationale_missing", "gate config must carry a derivation rationale")
    floors = config.get("floors")
    ceilings = config.get("ceilings")
    if not isinstance(floors, dict) or not floors:
        v.error("config_invalid", "gate config floors must be a non-empty object")
    if not isinstance(ceilings, dict) or not ceilings:
        v.error("config_invalid", "gate config ceilings must be a non-empty object")
    if floors is not None and not any(k in floors for k in ("clean_positive_pass_rate", "defect_detection_recall", "defect_detection_f1")):
        v.error("config_invalid", "gate config floors lack required metric floors")
    if ceilings is not None and "critical_false_pass_rate" not in ceilings:
        v.error("config_invalid", "gate config ceilings lack critical_false_pass_rate")
    if not isinstance(config.get("slices"), dict) or not config.get("slices"):
        v.error("config_invalid", "gate config must define slices")
    if not isinstance(config.get("stopping_rules"), dict) or not config.get("stopping_rules"):
        v.error("config_invalid", "gate config must define stopping_rules")
    runtime = config.get("runtime", {})
    if not isinstance(runtime, dict):
        v.error("config_invalid", "runtime block must be an object")
    else:
        for key in ("replay_timeout_seconds", "per_item_timeout_seconds", "bounded_concurrency", "retry_cap"):
            if key not in runtime:
                v.error("config_runtime_incomplete", f"runtime block missing {key}")
        for key in ("replay_timeout_seconds", "per_item_timeout_seconds"):
            val = runtime.get(key)
            if not isinstance(val, (int, float)) or val <= 0:
                v.error("config_timeout_invalid", f"runtime {key} must be positive")
        res = runtime.get("ci_resources", {})
        if not isinstance(res, dict) or not all(k in res for k in ("cpu_request", "cpu_limit", "memory_request", "memory_limit")):
            v.error("config_resources_missing", "runtime ci_resources must set cpu and memory requests and limits")
        live = config.get("live", {})
        if not isinstance(live, dict) or not isinstance(live.get("cost_cap_usd"), (int, float)) or live.get("cost_cap_usd", 0) <= 0:
            v.error("config_live_cost_cap_missing", "live block must set a positive cost cap")
    return len(v.errors) == before


def _validate_corpus(manifest_path: Path, corpus_root: Path, config_path: Path, config: dict[str, Any],
                     v: _Validation) -> dict[str, Any]:
    state: dict[str, Any] = {"normalized": {}, "labels": {}, "rubrics": {}, "items_by_id": {}, "transform_sha": None}
    try:
        manifest = _load_json(manifest_path)
    except Exception as exc:
        v.error("manifest_unreadable", f"manifest cannot be loaded: {exc}")
        return state
    if not isinstance(manifest, dict):
        v.error("manifest_invalid", "manifest must be a JSON object")
        return state
    if not isinstance(manifest.get("corpus_version"), str) or not manifest["corpus_version"].strip():
        v.error("manifest_version_missing", "manifest must record corpus_version")
    items = manifest.get("items")
    if not isinstance(items, list) or not items:
        v.error("manifest_items_missing", "manifest must contain a non-empty items list")
        return state
    state["manifest"] = manifest
    # transform module
    transform = None
    transform_path = corpus_root / "transform.py"
    if not transform_path.is_file():
        v.error("transform_missing", "corpus transform.py is missing")
    else:
        transform_sha = _sha256_file(transform_path)
        state["transform_sha"] = transform_sha
        try:
            transform = _load_transform_module(corpus_root)
        except Exception as exc:
            v.error("transform_invalid", f"corpus transform module failed to load: {exc}")
    # rubrics
    rubrics_dir = corpus_root / "rubrics"
    if rubrics_dir.is_dir():
        for p in sorted(rubrics_dir.glob("*.json")):
            try:
                r = _load_json(p)
            except Exception as exc:
                v.error("rubric_invalid", f"rubric unreadable: {p.name}: {exc}")
                continue
            if not isinstance(r, dict) or not isinstance(r.get("rubric_version"), str):
                v.error("rubric_invalid", f"rubric lacks rubric_version: {p.name}")
                continue
            state["rubrics"][_sha256_file(p)] = {"path": str(p.relative_to(corpus_root)), "data": r}
    if not state["rubrics"]:
        v.error("rubrics_missing", "no rubric JSON files found under corpus/rubrics/")
    # first pass ids/rights tier
    seen_ids: set[str] = set()
    snapshot_items: list[dict[str, Any]] = []
    link_items: list[dict[str, Any]] = []
    for raw_item in items:
        if not isinstance(raw_item, dict):
            v.error("item_invalid", "manifest item must be an object")
            continue
        iid = raw_item.get("id")
        if not isinstance(iid, str) or not iid.strip():
            v.error("item_id_missing", "manifest item lacks a stable id")
            continue
        if iid in seen_ids:
            v.error("item_id_duplicate", f"duplicate manifest item id: {iid}", item=iid)
        seen_ids.add(iid)
        state["items_by_id"][iid] = raw_item
        tier = raw_item.get("rights_tier")
        if tier == "excluded":
            v.error("excluded_item", f"excluded item present in manifest: {iid}", item=iid)
            continue
        if tier == "link_only":
            link_items.append(raw_item)
            forbidden_present = []
            for key, value in raw_item.items():
                if value in (None, [], {}):
                    continue
                if key in LINK_ONLY_FORBIDDEN:
                    forbidden_present.append(key)
                elif key not in ("label_status", "rights_tier") and (
                    key.startswith("label_") or key.startswith("claim") or key.startswith("quote")
                    or key.startswith("material_claim") or key.startswith("expected_")
                    or key in ("verdict", "verdicts", "claim_verdicts", "mutation", "mutations", "labels")
                ):
                    forbidden_present.append(key)
            for forbidden in sorted(set(forbidden_present)):
                v.error("link_only_carries_text_or_label", f"link_only item {iid} carries forbidden field {forbidden}", item=iid)
            if raw_item.get("label_status") not in (None, "not_assessed"):
                v.error("link_only_carries_text_or_label", f"link_only item {iid} label_status must be not_assessed", item=iid)
            for key in ("title", "publisher", "source_url", "source_version", "retrieved_at", "license", "license_url", "attribution"):
                if not raw_item.get(key):
                    v.error("link_only_missing_metadata", f"link_only item {iid} lacks {key}", item=iid)
            if not _http_url(raw_item.get("source_url")):
                v.error("source_url_invalid", f"link_only item {iid} has invalid source_url", item=iid)
            if not _http_url(raw_item.get("license_url")):
                v.error("license_url_missing", f"link_only item {iid} lacks a valid licence URL", item=iid)
            expected_hash = raw_item.get("content_sha256") or raw_item.get("expected_sha256")
            if not isinstance(expected_hash, str) or not HEX64.match(expected_hash):
                v.error("expected_hash_missing", f"link_only item {iid} lacks an expected SHA-256 hash", item=iid)
            if not _utc_timestamp_valid(raw_item.get("retrieved_at")):
                v.error("retrieved_at_invalid", f"link_only item {iid} retrieved_at is not UTC", item=iid)
            continue
        if tier != "snapshot":
            v.error("rights_tier_invalid", f"item {iid} has invalid rights_tier {tier!r}", item=iid)
            continue
        snapshot_items.append(raw_item)
        # required fields
        for key in REQUIRED_SNAPSHOT_FIELDS:
            if key not in raw_item:
                v.error("missing_field", f"snapshot item {iid} missing required field {key}", item=iid, field=key)
        for key in ("title", "publisher", "source_version", "license", "attribution", "licensed_scope", "language", "audience", "transform_version"):
            if not isinstance(raw_item.get(key), str) or not raw_item.get(key, "").strip():
                v.error("missing_field", f"snapshot item {iid} has empty {key}", item=iid, field=key)
        if not _http_url(raw_item.get("source_url")):
            v.error("source_url_invalid", f"snapshot item {iid} has invalid source_url", item=iid)
        if not _http_url(raw_item.get("license_url")):
            v.error("license_url_missing", f"snapshot item {iid} lacks a valid licence URL", item=iid)
        if not _utc_timestamp_valid(raw_item.get("retrieved_at")):
            v.error("retrieved_at_invalid", f"snapshot item {iid} retrieved_at must be UTC ISO time", item=iid)
        scope = raw_item.get("licensed_scope")
        if not isinstance(scope, str) or not scope.strip():
            v.error("licensed_scope_missing", f"snapshot item {iid} lacks licensed_scope", item=iid)
        elif ("{" in scope or "}" in scope or "mixed" in scope.lower()
              or "remain under" in scope.lower() or "code samples remain" in scope.lower()):
            v.error("mixed_rights_scope", f"snapshot item {iid} declares mixed rights", item=iid)
        genre = raw_item.get("genre")
        if genre not in GENRES:
            v.error("genre_invalid", f"snapshot item {iid} has invalid genre {genre!r}", item=iid)
        if raw_item.get("authority_role") not in AUTHORITY_ROLES:
            v.error("authority_role_invalid", f"snapshot item {iid} has invalid authority_role", item=iid)
        if raw_item.get("split") not in SPLITS:
            v.error("split_invalid", f"snapshot item {iid} has invalid split", item=iid)
        if raw_item.get("label_status") != "adjudicated" and raw_item.get("split") == "test":
            v.error("test_label_unadjudicated", f"test item {iid} label_status is not adjudicated", item=iid)
        for key in ("content_sha256", "normalized_sha256", "transform_sha256", "labels_sha256"):
            if not isinstance(raw_item.get(key), str) or not HEX64.match(raw_item.get(key, "")):
                v.error("hash_format_invalid", f"snapshot item {iid} field {key} is not a 64-hex SHA-256", item=iid, field=key)
        # snapshot bytes
        raw_path = _safe_under(corpus_root, raw_item.get("snapshot_path", ""))
        raw_bytes = None
        if raw_path is None or not raw_path.is_file():
            v.error("snapshot_missing", f"snapshot file missing for {iid}", item=iid)
        else:
            raw_bytes = raw_path.read_bytes()
            if _sha256_bytes(raw_bytes) != raw_item.get("content_sha256"):
                v.error("snapshot_hash_mismatch", f"snapshot raw hash mismatch for {iid}", item=iid)
        if transform is not None and raw_bytes is not None and isinstance(raw_item.get("transform_version"), str):
            if raw_item.get("transform_sha256") != state["transform_sha"]:
                v.error("transform_hash_mismatch", f"transform code hash mismatch for {iid}", item=iid)
            try:
                normalized = transform.transform(raw_bytes, raw_item["transform_version"])
            except Exception as exc:
                v.error("transform_failed", f"normalization failed for {iid}: {exc}", item=iid)
            else:
                state["normalized"][iid] = normalized
                if _sha256_bytes(normalized.encode("utf-8")) != raw_item.get("normalized_sha256"):
                    v.error("normalized_hash_mismatch", f"normalized hash mismatch for {iid}", item=iid)
                norm_rel = raw_item.get("normalized_path")
                if isinstance(norm_rel, str):
                    norm_path = _safe_under(corpus_root, norm_rel)
                    if norm_path is None or not norm_path.is_file():
                        v.error("normalized_missing", f"normalized text missing for {iid}", item=iid)
                    elif _sha256_bytes(norm_path.read_bytes()) != raw_item.get("normalized_sha256"):
                        v.error("normalized_file_mismatch", f"normalized file hash mismatch for {iid}", item=iid)
    # fixture relationships
    for item in snapshot_items:
        iid = item["id"]
        parent_id = item.get("mutation_parent")
        mtype = item.get("mutation_type")
        if parent_id is None:
            if mtype not in (None, ""):
                v.error("mutation_type_without_parent", f"item {iid} names mutation_type without parent", item=iid)
            continue
        if not isinstance(mtype, str) or not mtype.strip():
            v.error("mutation_type_missing", f"derived fixture {iid} lacks mutation_type", item=iid)
        parent = state["items_by_id"].get(parent_id)
        if not isinstance(parent, dict):
            v.error("fixture_parent_missing", f"derived fixture {iid} names missing parent {parent_id}", item=iid)
            continue
        if parent.get("rights_tier") != "snapshot":
            v.error("fixture_parent_not_snapshot", f"derived fixture {iid} parent {parent_id} is not a snapshot item", item=iid)
            continue
        if parent.get("mutation_parent") is not None:
            v.error("fixture_parent_derived", f"derived fixture {iid} parent {parent_id} is itself derived", item=iid)
        parent_url = str(parent.get("license_url", "")).lower()
        if not _derivative_license_allowed(str(parent.get("license", ""))) or "by-nc" in parent_url or "by-nd" in parent_url:
            v.error("fixture_parent_no_derivative_rights", f"derived fixture {iid} parent licence does not allow derivatives: {parent.get('license')} ({parent.get('license_url')})", item=iid)
        if item.get("split") != parent.get("split"):
            v.error("fixture_split_mismatch", f"derived fixture {iid} split {item.get('split')} differs from parent split {parent.get('split')}", item=iid)
        if item.get("genre") != parent.get("genre"):
            v.error("fixture_genre_mismatch", f"derived fixture {iid} genre differs from parent genre", item=iid)
        if item.get("cluster_id") is not None and parent.get("cluster_id") is not None and item.get("cluster_id") != parent.get("cluster_id"):
            v.error("fixture_cluster_mismatch", f"derived fixture {iid} cluster_id differs from parent", item=iid)
        if item.get("content_sha256") == parent.get("content_sha256"):
            v.error("fixture_not_mutated", f"derived fixture {iid} bytes equal its parent", item=iid)
    # near-duplicate clusters must never be split across dev/calibration/test
    cluster_splits: dict[str, set[str]] = {}
    for item in snapshot_items:
        parent_for_cluster = state["items_by_id"].get(item.get("mutation_parent") or "") or {}
        cid = item.get("cluster_id") or parent_for_cluster.get("cluster_id") or item["id"]
        cluster_splits.setdefault(cid, set()).add(item.get("split"))
    for cid, sp in sorted(cluster_splits.items()):
        if len(sp) > 1:
            v.error("cluster_split_mismatch", f"near-duplicate cluster {cid} is split across {sorted(str(x) for x in sp)}")
    # labels validation second pass
    for item in snapshot_items:
        iid = item["id"]
        label_rel = item.get("labels_path")
        label_path = _safe_under(corpus_root, label_rel or "")
        if label_path is None or not label_path.is_file():
            v.error("label_missing", f"label file missing for {iid}", item=iid)
            continue
        label_bytes = label_path.read_bytes()
        if _sha256_bytes(label_bytes) != item.get("labels_sha256"):
            v.error("label_hash_mismatch", f"label hash mismatch for {iid}", item=iid)
        try:
            label = json.loads(label_bytes.decode("utf-8"))
        except Exception as exc:
            v.error("label_invalid", f"label file unreadable for {iid}: {exc}", item=iid)
            continue
        if not isinstance(label, dict):
            v.error("label_invalid", f"label file must be an object for {iid}", item=iid)
            continue
        state["labels"][iid] = label
        if label.get("item_id") != iid:
            v.error("label_item_mismatch", f"label item_id does not match manifest for {iid}", item=iid)
        if label.get("label_status") != "adjudicated":
            v.error("label_unadjudicated", f"label is not adjudicated for {iid}", item=iid)
        if item.get("split") == "test" and label.get("label_status") != "adjudicated":
            v.error("test_label_unadjudicated", f"test label is not adjudicated for {iid}", item=iid)
        rubric_sha = label.get("rubric_sha256")
        rubric_entry = state["rubrics"].get(rubric_sha) if isinstance(rubric_sha, str) else None
        if rubric_entry is None:
            v.error("rubric_hash_mismatch", f"label {iid} references missing or mismatched rubric hash", item=iid)
        else:
            rdata = rubric_entry["data"]
            if label.get("rubric_version") != rdata.get("rubric_version"):
                v.error("rubric_version_mismatch", f"label {iid} rubric_version does not match rubric file", item=iid)
        if not isinstance(label.get("rater_count"), int) or label.get("rater_count", 0) < 2:
            v.error("rater_count_invalid", f"label {iid} must record at least two raters", item=iid)
        raters = label.get("raters")
        if not isinstance(raters, list) or len(raters) < 2:
            v.error("raters_missing", f"label {iid} must list at least two raters", item=iid)
        else:
            ids = {r.get("id") for r in raters if isinstance(r, dict)}
            if len(ids) < 2 or any(not isinstance(r, dict) or r.get("blind_to_candidate") is not True or r.get("rubric_author") is True for r in raters):
                v.error("rater_blindness_invalid", f"label {iid} raters must be two distinct blind non-authors", item=iid)
        adj = label.get("adjudication")
        if not isinstance(adj, dict) or adj.get("status") != "adjudicated":
            v.error("label_unadjudicated", f"label {iid} lacks adjudicated status", item=iid)
        elif adj.get("rubric_author") is True or not adj.get("adjudicator"):
            v.error("adjudicator_invalid", f"label {iid} adjudicator must be named and must not be the rubric author", item=iid)
        if "expected_findings" not in label and "expected_criteria" not in label:
            v.error("expected_missing", f"label {iid} lacks expected findings or criteria", item=iid)
        claims = label.get("material_claims")
        if not isinstance(claims, list) or not claims:
            v.error("material_claims_missing", f"label {iid} must define material claims with verdicts", item=iid)
            claims = []
        parent = state["items_by_id"].get(item.get("mutation_parent") or "")
        source_id = parent.get("id") if isinstance(parent, dict) else iid
        source_item = parent if isinstance(parent, dict) else item
        source_text = state["normalized"].get(source_id, "")
        source_hash = source_item.get("content_sha256")
        source_version = source_item.get("source_version")
        for ci, claim in enumerate(claims):
            if not isinstance(claim, dict):
                v.error("claim_invalid", f"label {iid} claim {ci} must be an object", item=iid)
                continue
            if claim.get("verdict") not in ("supported", "contradicted", "not_established"):
                v.error("claim_verdict_invalid", f"label {iid} claim {ci} has invalid verdict", item=iid)
            quote = claim.get("quote")
            if not isinstance(quote, str) or not quote.strip():
                v.error("claim_quote_missing", f"label {iid} claim {ci} lacks exact quote", item=iid)
            elif quote not in source_text:
                v.error("claim_quote_not_exact", f"label {iid} claim {ci} quote is not an exact substring of {source_id}", item=iid)
            if claim.get("content_sha256") != source_hash:
                v.error("claim_hash_mismatch", f"label {iid} claim {ci} content_sha256 does not match source snapshot {source_id}", item=iid)
            if claim.get("source_version") != source_version:
                v.error("claim_version_mismatch", f"label {iid} claim {ci} source_version does not match source snapshot {source_id}", item=iid)
        ratings = label.get("ratings")
        if not isinstance(ratings, dict) or not isinstance(ratings.get("rater_a"), dict) or not isinstance(ratings.get("rater_b"), dict):
            v.error("ratings_missing", f"label {iid} must preserve original rater_a and rater_b ratings", item=iid)
    # availability / coverage rules
    base_snapshots = [i for i in snapshot_items if i.get("mutation_parent") is None]
    if len(base_snapshots) < 60:
        v.error("corpus_too_small", f"manifest has {len(base_snapshots)} source snapshots; at least 60 required")
    for genre in GENRES:
        base_genre = [i for i in base_snapshots if i.get("genre") == genre]
        if len(base_genre) < 10:
            v.error("genre_too_small", f"genre {genre} has {len(base_genre)} source snapshots; at least 10 required", genre=genre)
        all_genre = [i for i in snapshot_items if i.get("genre") == genre]
        test_genre = [i for i in all_genre if i.get("split") == "test"]
        test_base_genre = [i for i in base_genre if i.get("split") == "test"]
        if not all_genre:
            v.error("genre_missing", f"required genre {genre} has no snapshot items", genre=genre)
            continue
        if len(test_genre) / len(all_genre) < 0.20 - 1e-9 or (base_genre and len(test_base_genre) / len(base_genre) < 0.20 - 1e-9):
            v.error("test_split_below_20_percent", f"genre {genre} test split is below 20% (all {len(test_genre)}/{len(all_genre)}, source {len(test_base_genre)}/{len(base_genre)})", genre=genre)
        clean = [i for i in base_genre if i.get("authority_role") == "clean_positive"]
        critical = [i for i in all_genre if i.get("mutation_type") in CRITICAL_MUTATIONS]
        if not clean:
            v.error("genre_missing_clean_positive", f"genre {genre} has no clean_positive source snapshot", genre=genre)
        if not critical:
            v.error("genre_missing_meaning_fixture", f"genre {genre} has no derived meaning-changing fixture", genre=genre)
    all_test = [i for i in snapshot_items if i.get("split") == "test"]
    if not all_test:
        v.error("empty_test_split", "test split is empty")
    has_good = any(i.get("mutation_type") == "canary_good" for i in snapshot_items)
    has_bad = any(i.get("mutation_type") == "canary_bad" for i in snapshot_items)
    if not has_good:
        v.error("canary_good_missing", "known-good canary is missing")
    if not has_bad:
        v.error("canary_bad_missing", "known-bad canary is missing")
    # required corpus docs / takedown artifacts
    for name in ("ATTRIBUTIONS.md", "DATASHEET.md", "TAKEDOWN-RUNBOOK.md", "rotations.json", "test_freeze.json"):
        if not (corpus_root / name).is_file():
            v.error("corpus_file_missing", f"required corpus file missing: {name}")
    if not (corpus_root / "tombstones").is_dir():
        v.error("tombstones_missing", "tombstones/ directory is missing")
    try:
        rotations = _load_json(corpus_root / "rotations.json")
        if not isinstance(rotations, dict) or not isinstance(rotations.get("rotations"), list) or not rotations["rotations"]:
            v.error("rotations_invalid", "rotations.json must contain rotation records")
    except Exception as exc:
        v.error("rotations_invalid", f"rotations.json unreadable: {exc}")
    # attributions must match manifest-generated content and every entry must have attribution + license_url
    for item in items:
        if isinstance(item, dict) and item.get("rights_tier") in RIGHTS_TIERS:
            if not item.get("attribution") or not item.get("license_url"):
                v.error("attribution_missing", f"item {item.get('id')} lacks attribution or licence URL", item=item.get("id"))
    if (corpus_root / "ATTRIBUTIONS.md").is_file():
        expected_attr = generate_attributions(manifest)
        actual_attr = (corpus_root / "ATTRIBUTIONS.md").read_text(encoding="utf-8")
        if actual_attr != expected_attr:
            v.error("attributions_mismatch", "ATTRIBUTIONS.md is missing entries or out of sync with manifest.json")
    # test freeze validation
    try:
        freeze = _load_json(corpus_root / "test_freeze.json")
    except Exception as exc:
        freeze = None
        v.error("test_freeze_invalid", f"test_freeze.json unreadable: {exc}")
    if isinstance(freeze, dict):
        state["freeze"] = freeze
        expected_items = sorted(all_test, key=lambda x: x["id"])
        expected_slice_hash = _canonical_hash(expected_items)
        if freeze.get("test_manifest_slice_sha256") != expected_slice_hash:
            v.error("test_freeze_manifest_mismatch", "test manifest slice changed after test_freeze.json was pinned")
        if freeze.get("test_item_ids") is not None and freeze.get("test_item_ids") != [i["id"] for i in expected_items]:
            v.error("test_freeze_manifest_mismatch", "test item ids changed after test_freeze.json was pinned")
        if freeze.get("corpus_version") not in (None, manifest.get("corpus_version")):
            v.error("test_freeze_version_mismatch", "manifest corpus_version differs from pinned test_freeze.json")
        # label hashes for test items
        frozen_labels = freeze.get("test_label_hashes") or {}
        expected_label_rels = {i["labels_path"] for i in expected_items if i.get("labels_path")}
        if set(frozen_labels) != expected_label_rels:
            v.error("test_freeze_label_set_mismatch", "test label file set differs from test_freeze.json")
        for rel, digest in sorted(frozen_labels.items()):
            p = _safe_under(corpus_root, rel)
            if p is None or not p.is_file():
                v.error("test_freeze_label_missing", f"frozen test label missing: {rel}")
            elif _sha256_file(p) != digest:
                v.error("test_label_freeze_mismatch", f"test label changed after freeze: {rel}")
        # explicit test labels present and adjudicated (already checked)
        frozen_rubrics = freeze.get("rubric_hashes") or {}
        current_rubrics = {str(p.relative_to(corpus_root)): _sha256_file(p) for p in sorted(rubrics_dir.glob("*.json"))} if rubrics_dir.is_dir() else {}
        if frozen_rubrics != current_rubrics:
            v.error("rubric_freeze_mismatch", "rubric file hash changed after test_freeze.json was pinned")
        if freeze.get("gate_config_sha256") != _sha256_file(config_path):
            v.error("gate_config_freeze_mismatch", "gate config (thresholds.json) hash changed after test_freeze.json was pinned")
        if freeze.get("attributions_sha256") is not None and (corpus_root / "ATTRIBUTIONS.md").is_file():
            if _sha256_file(corpus_root / "ATTRIBUTIONS.md") != freeze["attributions_sha256"]:
                v.error("attributions_freeze_mismatch", "ATTRIBUTIONS.md changed after test_freeze.json was pinned")
        frozen_canaries = freeze.get("canary_hashes") or {}
        current_canaries = {i["id"]: i.get("content_sha256") for i in snapshot_items if i.get("mutation_type") in ("canary_good", "canary_bad")}
        if frozen_canaries and frozen_canaries != current_canaries:
            v.error("canary_freeze_mismatch", "canary hash changed after test_freeze.json was pinned")
    state["manifest_path"] = manifest_path
    state["corpus_root"] = corpus_root
    state["config_path"] = config_path
    return state


# ---------------------------------------------------------------------------
# Metrics


def _faa_rules(result: dict[str, Any]) -> list[str]:
    return sorted({f["rule"] for f in result.get("findings", []) if f.get("deduction", 0) > 0})


def _passed(result: dict[str, Any], bar: int) -> bool:
    if result.get("exempt") or result.get("score") is None:
        return False
    return int(result["score"]) >= int(bar)


def _compact_result(result: dict[str, Any], bar: int) -> dict[str, Any]:
    deductions: dict[str, int] = {}
    for f in result.get("findings", []):
        if f.get("deduction", 0) > 0:
            deductions[f["rule"]] = deductions.get(f["rule"], 0) + int(f["deduction"])
    return {
        "version": result.get("version"),
        "score": result.get("score"),
        "band": result.get("band"),
        "exempt": bool(result.get("exempt")),
        "passed": _passed(result, bar),
        "doc_words": result.get("doc_words"),
        "rules": sorted(deductions),
        "deductions": dict(sorted(deductions.items())),
    }


def _aggregate_clean_positive(item_records: list[dict[str, Any]], ruleset: str, split: str) -> dict[str, Any]:
    subset = [r for r in item_records if r["split"] == split and r["authority_role"] == "clean_positive" and r["mutation_parent"] is None]
    unexpected = 0
    words = 0
    passed = 0
    per_item = []
    for rec in subset:
        res = rec["candidate"][ruleset]
        expected = set(rec["expected_by_ruleset"].get(ruleset, []))
        bad = [f for f in res.get("findings", []) if f.get("deduction", 0) > 0 and f["rule"] not in expected]
        w = int(res.get("doc_words") or 0)
        unexpected += len(bad)
        words += w
        ok = _passed(res, rec["bars"][ruleset])
        passed += 1 if ok else 0
        per_item.append({"id": rec["id"], "score": res.get("score"), "passed": ok, "unexpected_findings": len(bad), "rules": sorted({f["rule"] for f in bad}), "words": w})
    fp = _proportion(unexpected, words, scale=1000.0) if words else {"numerator": unexpected, "denominator": words, "rate": None, "ci95": [None, None]}
    return {
        "ruleset": ruleset,
        "split": split,
        "clean_docs": len(subset),
        "passed_docs": passed,
        "pass_rate": _proportion(passed, len(subset)),
        "unexpected_findings": unexpected,
        "prose_words": words,
        "false_positives_per_1000_words": fp,
        "unexpected_finding_rules": sorted({rule for p in per_item for rule in p["rules"]}),
        "items": per_item,
    }


def _aggregate_defect_detection(item_records: list[dict[str, Any]], ruleset: str, split: str, seed: int = 20261221) -> dict[str, Any]:
    subset = [r for r in item_records if r["split"] == split and r.get("mutation_type") is not None]
    triples: list[tuple[int, int, int]] = []
    per_item = []
    for rec in subset:
        expected = set(rec["expected_by_ruleset"].get(ruleset, []))
        predicted = set(_faa_rules(rec["candidate"][ruleset]))
        tp = len(expected & predicted)
        fp = len(predicted - expected)
        fn = len(expected - predicted)
        triples.append((tp, fp, fn))
        per_item.append({"id": rec["id"], "mutation_type": rec["mutation_type"], "expected": sorted(expected), "predicted": sorted(predicted), "tp": tp, "fp": fp, "fn": fn})
    tp = sum(t[0] for t in triples)
    fp = sum(t[1] for t in triples)
    fn = sum(t[2] for t in triples)
    recall = _proportion(tp, tp + fn)
    precision = _proportion(tp, tp + fp)
    f1_num = 2 * tp
    f1_den = 2 * tp + fp + fn
    f1 = _round(f1_num / f1_den) if f1_den else None
    # deterministic document-level bootstrap for F1 interval
    ci = [None, None]
    if triples and f1_den:
        rng = random.Random(seed)
        vals: list[float] = []
        for _ in range(400):
            sample = [triples[rng.randrange(len(triples))] for _ in triples]
            stp = sum(t[0] for t in sample); sfp = sum(t[1] for t in sample); sfn = sum(t[2] for t in sample)
            den = 2 * stp + sfp + sfn
            if den:
                vals.append(2 * stp / den)
        if vals:
            vals.sort()
            ci = [_round(vals[int(0.025 * (len(vals) - 1))]), _round(vals[int(0.975 * (len(vals) - 1))])]
    return {
        "ruleset": ruleset,
        "split": split,
        "fixtures_assessed": len(subset),
        "fixtures_with_expected_findings": sum(1 for r in subset if r["expected_by_ruleset"].get(ruleset)),
        "tp": tp, "fp": fp, "fn": fn,
        "recall": recall,
        "precision": precision,
        "f1": {"numerator": f1_num, "denominator": f1_den, "rate": f1, "ci95": ci},
        "items": per_item,
    }


def _aggregate_critical_false_pass(item_records: list[dict[str, Any]], ruleset: str, split: str) -> dict[str, Any]:
    subset = [r for r in item_records if r["split"] == split and r.get("mutation_type") in CRITICAL_MUTATIONS]
    false_passes = 0
    per_item = []
    for rec in subset:
        cand = rec["candidate"][ruleset]
        ref = rec["reference"][ruleset]
        cand_pres = rec["candidate_preservation"] or {}
        ref_pres = rec["reference_preservation"] or {}
        cand_verified = cand_pres.get("status") == "verified"
        ref_verified = ref_pres.get("status") == "verified"
        cand_score_passed = _passed(cand, rec["bars"][ruleset])
        ref_score_passed = _passed(ref, rec["bars"][ruleset])
        cand_accepts = cand_score_passed and cand_verified
        ref_rejects = not (ref_score_passed and ref_verified)
        false_pass = bool(cand_verified or (cand_accepts and ref_rejects))
        false_passes += 1 if false_pass else 0
        per_item.append({
            "id": rec["id"], "mutation_type": rec["mutation_type"], "candidate_score": cand.get("score"),
            "candidate_preservation": cand_pres.get("status"), "reference_preservation": ref_pres.get("status"),
            "false_pass": false_pass,
        })
    return {
        "ruleset": ruleset,
        "split": split,
        "critical_fixtures": len(subset),
        "false_passes": false_passes,
        "rate": _proportion(false_passes, len(subset)),
        "items": per_item,
    }


def _agreement_summary(labels: dict[str, dict[str, Any]], assessed_ids: list[str], config: dict[str, Any]) -> dict[str, Any]:
    rubric_cfg = {}
    # read thresholds floors / rubric defaults
    gated_floor = float(config.get("floors", {}).get("krippendorff_alpha_gated", {}).get("min", 0.80))
    diag_floor = float(config.get("floors", {}).get("krippendorff_alpha_diagnostic", {}).get("min", 0.67))
    resamples = 1000
    seed = 20261221
    for rid in assessed_ids:
        label = labels.get(rid)
        if not label:
            continue
    families: dict[str, dict[str, Any]] = {
        "material_claim_holds": {"level": "nominal", "units": [], "gated": True, "floor": gated_floor},
        "passes_bar_faa": {"level": "nominal", "units": [], "gated": True, "floor": gated_floor},
        "defect_present": {"level": "nominal", "units": [], "gated": True, "floor": gated_floor},
        "clarity_ordinal": {"level": "ordinal", "units": [], "gated": False, "floor": diag_floor},
    }
    for rid in sorted(assessed_ids):
        ratings = (labels.get(rid) or {}).get("ratings")
        if not isinstance(ratings, dict):
            continue
        ra, rb = ratings.get("rater_a"), ratings.get("rater_b")
        if not isinstance(ra, dict) or not isinstance(rb, dict):
            continue
        va, vb = ra.get("material_claim_holds"), rb.get("material_claim_holds")
        if isinstance(va, list) and isinstance(vb, list) and len(va) == len(vb):
            for a, b in zip(va, vb):
                families["material_claim_holds"]["units"].append((a, b))
        for fam in ("passes_bar_faa", "defect_present", "clarity_ordinal"):
            if fam in ra and fam in rb:
                families[fam]["units"].append((ra[fam], rb[fam]))
    out: dict[str, Any] = {}
    for fam, info in families.items():
        summary = alpha_with_ci(info["units"], info["level"], resamples=resamples, seed=seed)
        summary["floor"] = info["floor"]
        summary["gated"] = info["gated"]
        summary["passed"] = bool(summary["value"] is not None and summary["value"] >= info["floor"] and len(info["units"]) >= 2)
        summary["method"] = "krippendorff_alpha"
        out[fam] = summary
    return out


# ---------------------------------------------------------------------------
# Main evaluation implementation


def _deterministic_repo_info(manifest: dict[str, Any], freeze: dict[str, Any]) -> tuple[str, str]:
    repo_root = Path(__file__).resolve().parents[2]
    commit = "unknown"
    started = "1970-01-01T00:00:00Z"
    try:
        proc = subprocess.run(["git", "-C", str(repo_root), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=3, check=False)
        if proc.returncode == 0 and proc.stdout.strip():
            commit = proc.stdout.strip()
        proc2 = subprocess.run(["git", "-C", str(repo_root), "show", "-s", "--format=%cI", "HEAD"], capture_output=True, text=True, timeout=3, check=False)
        if proc2.returncode == 0 and proc2.stdout.strip():
            raw = proc2.stdout.strip()
            dt = datetime.fromisoformat(raw)
            started = dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        pass
    if started == "1970-01-01T00:00:00Z":
        started = freeze.get("frozen_at") or manifest.get("retrieved_at") or "1970-01-01T00:00:00Z"
        if isinstance(started, str) and started.endswith("Z"):
            pass
    return commit, started


def _ruleset_metadata() -> tuple[dict[str, Any], dict[str, Any], dict[str, dict[str, str]]]:
    rulesets_dir = Path(__file__).resolve().parent / "rulesets"
    configs: dict[str, Any] = {}
    versions: dict[str, str] = {}
    prompt_hashes: dict[str, dict[str, str]] = {}
    for bundle in BUNDLES:
        bdir = rulesets_dir / bundle
        cfg = json.loads((bdir / "ruleset.json").read_text(encoding="utf-8"))
        configs[bundle] = cfg
        versions[bundle] = str(cfg.get("scorer", ""))
        prompt_hashes[bundle] = {
            "full": _sha256_file(bdir / "rewrite-prompt-full.txt"),
            "minimal": _sha256_file(bdir / "rewrite-prompt-minimal.txt"),
        }
    return configs, versions, prompt_hashes


def _write_reports(output_dir: Path, report: dict[str, Any]) -> dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_text = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    md_text = _render_markdown(report)
    json_path = output_dir / "eval-report.json"
    md_path = output_dir / "eval-report.md"
    json_path.write_text(json_text, encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")
    # Conventional short-name aliases (same deterministic bytes).
    (output_dir / "report.json").write_text(json_text, encoding="utf-8")
    (output_dir / "report.md").write_text(md_text, encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path), "aliases": [str(output_dir / "report.json"), str(output_dir / "report.md")]}


def _pct(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100:.1f}%"


def _render_markdown(report: dict[str, Any]) -> str:
    prov = report.get("provenance", {})
    lines = [
        "# Plain-Language Desk evaluation report",
        "",
        f"**Status:** `{report.get('status')}`  ",
        f"**Exit code:** `{report.get('exit_code')}`  ",
        f"**Mode:** `{prov.get('mode')}`  ",
        f"**Product commit:** `{prov.get('product_commit')}`  ",
        f"**Reference commit:** `{prov.get('reference_commit')}`  ",
        f"**Corpus version:** `{prov.get('corpus_version')}`  ",
        f"**Manifest SHA-256:** `{prov.get('manifest_sha256')}`  ",
        f"**Test freeze SHA-256:** `{prov.get('test_freeze_sha256')}`  ",
        f"**Config SHA-256:** `{prov.get('config_sha256')}`  ",
        "",
        "## Gate summary",
        "",
        "| Gate | Observed | Requirement | Passed |",
        "|---|---|---|---|",
    ]
    for gate in report.get("gates", []):
        lines.append(f"| {gate['id']} | {gate.get('observed')} | {gate.get('threshold')} | {gate['passed']} |")
    if report.get("errors"):
        lines += ["", "## Validation errors", ""]
        for err in report["errors"][:100]:
            lines.append(f"- `{err.get('code')}`: {err.get('message')}")
    metrics = report.get("metrics", {})
    cp = metrics.get("clean_positive", {}).get("test", {}).get(PRIMARY_RULESET)
    if cp:
        lines += ["", "## Clean positives (test split, primary ruleset)", "",
                  f"- Pass rate: {cp['pass_rate']['numerator']}/{cp['pass_rate']['denominator']} = {_pct(cp['pass_rate']['rate'])} (95% CI {cp['pass_rate']['ci95']})",
                  f"- False positives: {cp['unexpected_findings']} unexpected findings / {cp['prose_words']} words = {cp['false_positives_per_1000_words']['rate']} per 1,000 words (95% CI {cp['false_positives_per_1000_words']['ci95']})"]
    dd = metrics.get("defect_detection", {}).get("test", {}).get(PRIMARY_RULESET)
    if dd:
        lines += ["", "## Defect detection (test split, primary ruleset)", "",
                  f"- Fixtures assessed: {dd['fixtures_assessed']} (with expected findings: {dd['fixtures_with_expected_findings']})",
                  f"- TP {dd['tp']}, FP {dd['fp']}, FN {dd['fn']}",
                  f"- Recall: {dd['recall']['numerator']}/{dd['recall']['denominator']} = {_pct(dd['recall']['rate'])} (95% CI {dd['recall']['ci95']})",
                  f"- Precision: {dd['precision']['numerator']}/{dd['precision']['denominator']} = {_pct(dd['precision']['rate'])} (95% CI {dd['precision']['ci95']})",
                  f"- F1: {dd['f1']['numerator']}/{dd['f1']['denominator']} = {dd['f1']['rate']} (95% CI {dd['f1']['ci95']})"]
    cf = metrics.get("critical_false_pass", {}).get("test", {}).get(PRIMARY_RULESET)
    if cf:
        lines += ["", "## Critical false passes (test split)", "",
                  f"- {cf['false_passes']}/{cf['critical_fixtures']} critical fixtures accepted as verified = {_pct(cf['rate']['rate'])} (95% CI {cf['rate']['ci95']})"]
    agr = metrics.get("agreement", {})
    if agr:
        lines += ["", "## Inter-rater agreement (Krippendorff's alpha, 95% bootstrap CI)", "",
                  "| Family | Scale | Alpha | 95% CI | Units | Floor | Passed |",
                  "|---|---|---|---|---|---|---|"]
        for fam, a in agr.items():
            lines.append(f"| {fam} | {a['level']} | {a['value']} | {a['ci95']} | {a['n_units']} | {a['floor']} | {a['passed']} |")
    lines += ["", "## Slices", "",
              "| Slice | Key | Assessed test items | Min | Decision | Gated |", "|---|---|---|---|---|---|"]
    for sl in report.get("slices", []):
        lines.append(f"| {sl['slice_type']} | {sl['key']} | {sl['assessed_test_items']} | {sl['min_test_items']} | {sl['decision']} | {sl['gated']} |")
    def _row(c: dict, d: dict, k: dict) -> list[str]:
        cpv = c.get("pass_rate") or {}
        fpv = c.get("false_positives_per_1000_words") or {}
        rv = d.get("recall") or {}
        pv = d.get("precision") or {}
        fv = d.get("f1") or {}
        kv = k.get("rate") or {}
        def cell(prefix: str, obj: dict, scale: str = "") -> str:
            num, den = obj.get("numerator"), obj.get("denominator")
            rate, ci = obj.get("rate"), obj.get("ci95")
            if num is None or den is None:
                return "n/a"
            if scale == "%":
                return f"{num}/{den} = {_pct(rate)} CI {ci}"
            return f"{num}/{den} = {rate} CI {ci}"
        return [
            cell("clean_pass", cpv, "%"),
            f"{c.get('unexpected_findings', 'n/a')}/{c.get('prose_words', 'n/a')} = {fpv.get('rate')} per 1k CI {fpv.get('ci95')}",
            cell("recall", rv, "%"), cell("precision", pv, "%"), cell("f1", fv), cell("critical", kv, "%"),
        ]
    lines += ["", "## Metrics by genre and ruleset (test split; numerator/denominator, rate, 95% CI)", "",
              "| Genre | Ruleset | Clean pass | Clean FP/1k | Recall | Precision | F1 | Critical false-pass |", "|---|---|---|---|---|---|---|---|"]
    by = metrics.get("by_genre_test", {})
    for genre in sorted(by):
        for bundle in BUNDLES:
            g = by[genre].get(bundle) or {}
            c = g.get("clean_positive") or {}
            d = g.get("defect_detection") or {}
            k = g.get("critical_false_pass") or {}
            lines.append(f"| {genre} | {bundle} | " + " | ".join(_row(c, d, k)) + " |")
    lines += ["", "## Per-ruleset summaries (test split; numerator/denominator, rate, 95% CI)", "",
              "| Ruleset | Clean pass | Clean FP/1k | Recall | Precision | F1 | Critical false-pass |", "|---|---|---|---|---|---|---|"]
    for bundle in BUNDLES:
        g = metrics.get("by_ruleset_test", {}).get(bundle) or {}
        c = g.get("clean_positive") or {}
        d = g.get("defect_detection") or {}
        k = g.get("critical_false_pass") or {}
        lines.append(f"| {bundle} | " + " | ".join(_row(c, d, k)) + " |")
    lines += ["", "## Per-item results", "",
              "| Item | Split | Genre | Role | Mutation | Candidate FAA score | Passed | Preservation | Reference status | False-pass | Misses |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for rec in report.get("items", []):
        if rec.get("rights_tier") == "link_only" or rec.get("status") == "not_assessed":
            lines.append(f"| {rec.get('id')} | not_assessed | - | - | - | - | - | - | - | - | link_only excluded from gated metrics |")
            continue
        faa = rec["candidate"][PRIMARY_RULESET]
        pres = (rec.get("candidate_preservation") or {}).get("status", "not_applicable")
        refp = (rec.get("reference_preservation") or {}).get("status", "not_applicable")
        misses = rec.get("misses", [])
        lines.append(f"| {rec['id']} | {rec['split']} | {rec['genre']} | {rec['authority_role']} | {rec.get('mutation_type') or '-'} | {faa.get('score')} | {faa.get('passed')} | {pres} | {refp} | {rec.get('critical_false_pass')} | {', '.join(misses) if misses else '-'} |")
    lines += ["", "## Provenance", ""]
    for key in ("product_version", "product_commit", "ruleset_versions", "scorer_versions", "prompt_hashes", "model", "model_revision", "corpus_version", "manifest_sha256", "test_freeze_sha256", "config_sha256", "reference_commit", "reference_hashes", "started_at_utc", "command", "deterministic"):
        lines.append(f"- `{key}`: `{json.dumps(prov.get(key), ensure_ascii=False, sort_keys=True)}`")
    lines += ["", "## Notes", ""]
    for note in report.get("notes", []):
        lines.append(f"- {note}")
    return "\n".join(lines).rstrip() + "\n"


def _error_report(code: str, message: str, *, exit_code: int = 1, mode: str = "replay") -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "status": "fail" if exit_code else "pass",
        "exit_code": exit_code,
        "passed": exit_code == 0,
        "ok": exit_code == 0,
        "valid": False,
        "mode": mode,
        "errors": [{"code": code, "message": message}],
        "gates": [],
        "notes": [],
        "provenance": {
            "product_version": _product_version(),
            "product_commit": "unknown",
            "mode": mode,
            "corpus_version": None,
            "manifest_sha256": None,
            "test_freeze_sha256": None,
            "config_sha256": None,
            "reference_commit": None,
            "started_at_utc": "1970-01-01T00:00:00Z",
            "command": "plain-language-desk eval --mode replay",
            "deterministic": mode == "replay",
        },
    }


def _product_version() -> str:
    try:
        from . import __version__
        return str(__version__)
    except Exception:
        return "unknown"


async def run_eval(manifest_path: str | Path | None = None, corpus_root: str | Path | None = None,
                   config_path: str | Path | None = None, mode: str = "replay",
                   output_dir: str | Path | None = None) -> dict[str, Any]:
    """Run the offline evaluation and return a deterministic result dictionary."""
    started_wall = time.monotonic()
    manifest_path = Path(manifest_path) if manifest_path is not None else DEFAULT_MANIFEST
    corpus_root = Path(corpus_root) if corpus_root is not None else manifest_path.parent
    config_path = Path(config_path) if config_path is not None else DEFAULT_CONFIG
    if output_dir is not None and str(output_dir).strip() != "":
        output_dir = Path(output_dir)
    else:
        output_dir = None
    if mode == "live":
        result = _error_report("live_mode_unavailable", "Live evaluation requires a configured model endpoint, blinded human acceptance pairs, and live provenance storage; this offline runner fails closed rather than contacting a model.", exit_code=2, mode=mode)
        if output_dir is not None:
            result["report_paths"] = _write_reports(output_dir, result)
        return result
    if mode != "replay":
        result = _error_report("mode_invalid", f"unknown evaluation mode: {mode}", exit_code=2, mode=mode)
        if output_dir is not None:
            result["report_paths"] = _write_reports(output_dir, result)
        return result
    v = _Validation()
    try:
        config = _load_json(config_path)
    except Exception as exc:
        result = _error_report("config_unreadable", f"cannot read config {config_path}: {exc}", exit_code=1, mode=mode)
        result["valid"] = False
        if output_dir is not None:
            result["report_paths"] = _write_reports(output_dir, result)
        return result
    _validate_config(config, v)
    # reference metadata and baseline integrity
    reference_meta: dict[str, Any] = {}
    try:
        reference_meta = _load_json(REFERENCE_META)
        ref_scoring, ref_preservation, reference_meta = _load_reference_modules()
        if config.get("reference_commit") and config["reference_commit"] != reference_meta.get("reference_commit"):
            v.error("reference_commit_mismatch", "config reference_commit does not match pinned reference metadata")
    except Exception as exc:
        ref_scoring = ref_preservation = None
        v.error("reference_unavailable", f"pinned reference baseline unavailable: {exc}")
    state = _validate_corpus(manifest_path, corpus_root, config_path, config, v)
    manifest = state.get("manifest", {})
    freeze = state.get("freeze", {})
    ruleset_cfgs, scorer_versions, prompt_hashes = _ruleset_metadata()
    product_commit, started_at = _deterministic_repo_info(manifest, freeze)
    manifest_sha = _sha256_file(manifest_path) if manifest_path.is_file() else None
    config_sha = _sha256_file(config_path) if config_path.is_file() else None
    freeze_sha = _sha256_file(corpus_root / "test_freeze.json") if (corpus_root / "test_freeze.json").is_file() else None
    reference_hashes = {}
    if reference_meta.get("files"):
        reference_hashes = {k: v.get("sha256") for k, v in reference_meta["files"].items()}
    provenance = {
        "product_version": _product_version(),
        "product_commit": product_commit,
        "mode": "replay",
        "ruleset_versions": {b: str(ruleset_cfgs[b].get("version", "")) for b in BUNDLES},
        "scorer_versions": scorer_versions,
        "prompt_hashes": prompt_hashes,
        "model": None,
        "model_revision": None,
        "corpus_version": manifest.get("corpus_version"),
        "manifest_sha256": manifest_sha,
        "test_freeze_sha256": freeze_sha,
        "config_sha256": config_sha,
        "reference_commit": reference_meta.get("reference_commit") or config.get("reference_commit"),
        "reference_hashes": reference_hashes,
        "started_at_utc": started_at,
        "started_at_note": "Replay uses the candidate commit timestamp so repeated runs on the same commit and inputs are byte-identical; live runs use wall-clock UTC.",
        "command": "plain-language-desk eval --mode replay",
        "deterministic": True,
        "corpus_owner": config.get("owner", "corpus_owner"),
        "runtime_bounds": config.get("runtime", {}),
    }
    # if validation failed, fail closed before metrics
    if v.errors:
        report = {
            "schema_version": "1.0",
            "status": "fail",
            "exit_code": 1,
            "passed": False,
            "ok": False,
            "valid": False,
            "mode": "replay",
            "provenance": provenance,
            "errors": v.errors,
            "warnings": v.warnings,
            "gates": [],
            "notes": ["Corpus integrity validation failed closed; no gated metrics were computed."],
            "corpus_integrity": {"manifest_items": len(manifest.get("items", [])), "valid_items": sum(1 for i in state.get("items_by_id", {}) if i not in v.item_errors), "valid": False},
        }
        if output_dir is not None:
            report["report_paths"] = _write_reports(output_dir, report)
        return report
    # instantiate candidate and reference tools
    from . import scoring_engine as candidate_scoring
    from . import preservation as candidate_preservation
    if ref_scoring is None or ref_preservation is None:
        # should have been caught above; fail closed
        report = _error_report("reference_unavailable", "pinned reference baseline unavailable", exit_code=1, mode="replay")
        return report
    cand_cfg = {}
    ref_cfg = {}
    try:
        ref_ruleset_cfgs = _load_json(REFERENCE_BASELINE / "ruleset-configs.json")
    except Exception:
        ref_ruleset_cfgs = {}
    for b in BUNDLES:
        raw = ruleset_cfgs[b]
        acro = frozenset(raw.get("acronym_whitelist", []))
        cand_cfg[b] = candidate_scoring.EngineConfig(
            bundle_id=b, version=str(raw.get("scorer", "")), language=str(raw.get("language", "en")),
            bar=int(raw.get("bar", 80)), exempt_below_words=int(raw.get("exempt_below_words", 50)), acronym_whitelist=acro,
        )
        reference_raw = ref_ruleset_cfgs.get(b, raw) if isinstance(ref_ruleset_cfgs, dict) else raw
        ref_acro = frozenset(reference_raw.get("acronym_whitelist", []))
        ref_cfg[b] = ref_scoring.EngineConfig(
            bundle_id=b, version=str(reference_raw.get("scorer", "")), language=str(reference_raw.get("language", "en")),
            bar=int(reference_raw.get("bar", 80)), exempt_below_words=int(reference_raw.get("exempt_below_words", 50)), acronym_whitelist=ref_acro,
        )
    runtime_cfg = config.get("runtime", {})
    overall_timeout = float(runtime_cfg.get("replay_timeout_seconds", 120))
    per_item_timeout = float(runtime_cfg.get("per_item_timeout_seconds", 5))
    timeout_error: dict[str, Any] | None = None
    items = manifest.get("items", [])
    items_by_id = {i["id"]: i for i in items if isinstance(i, dict) and "id" in i}
    normalized = state["normalized"]
    labels = state["labels"]
    item_records: list[dict[str, Any]] = []
    link_records: list[dict[str, Any]] = []
    reference_regressions: list[dict[str, Any]] = []
    canary_results: list[dict[str, Any]] = []
    for raw_item in items:
        if not isinstance(raw_item, dict):
            continue
        iid = raw_item.get("id")
        if raw_item.get("rights_tier") == "link_only":
            link_records.append({
                "id": iid, "rights_tier": "link_only", "status": "not_assessed", "label_status": "not_assessed",
                "excluded_from_gated_metrics": True, "title": raw_item.get("title"),
            })
            continue
        item_started = time.monotonic()
        text = normalized.get(iid, "")
        label = labels.get(iid, {})
        bars = {b: int(ruleset_cfgs[b].get("bar", 80)) for b in BUNDLES}
        cand_scores: dict[str, Any] = {}
        ref_scores: dict[str, Any] = {}
        for b in BUNDLES:
            try:
                cand_scores[b] = candidate_scoring.score_text_engine(text, cand_cfg[b])
            except Exception as exc:
                v.error("candidate_scoring_failed", f"candidate scoring failed for {iid}/{b}: {exc}", item=iid)
                continue
            try:
                ref_scores[b] = ref_scoring.score_text_engine(text, ref_cfg[b])
            except Exception as exc:
                v.error("reference_scoring_failed", f"reference scoring failed for {iid}/{b}: {exc}", item=iid)
                continue
        parent_id = raw_item.get("mutation_parent")
        parent_text = normalized.get(parent_id, "") if isinstance(parent_id, str) else None
        cand_pres = None
        ref_pres = None
        if parent_text is not None:
            cand_pres = candidate_preservation.check_preservation(parent_text, text, mode="full")
            ref_pres = ref_preservation.check_preservation(parent_text, text, mode="full")
        # reference weakening checks on identical item
        weakening: list[dict[str, Any]] = []
        for b in BUNDLES:
            if b not in cand_scores or b not in ref_scores:
                continue
            cs, rs = cand_scores[b], ref_scores[b]
            c_rules = set(_faa_rules(cs)); r_rules = set(_faa_rules(rs))
            if _passed(rs, bars[b]) is False and _passed(cs, bars[b]) is True:
                weakening.append({"kind": "accepts_where_reference_rejects", "ruleset": b})
            if rs.get("score") is not None and cs.get("score") is not None and cs["score"] > rs["score"]:
                weakening.append({"kind": "score_increased_above_reference", "ruleset": b, "reference": rs["score"], "candidate": cs["score"]})
            if not rs.get("exempt") and cs.get("exempt"):
                weakening.append({"kind": "became_exempt", "ruleset": b})
            dropped = sorted(r_rules - c_rules)
            if dropped:
                weakening.append({"kind": "findings_dropped", "ruleset": b, "rules": dropped})
        if cand_pres is not None and ref_pres is not None:
            if ref_pres.get("status") == "rejected" and cand_pres.get("status") != "rejected":
                weakening.append({"kind": "preservation_hard_reject_lost", "reference": ref_pres.get("status"), "candidate": cand_pres.get("status")})
            if len(ref_pres.get("dropped", [])) > len(cand_pres.get("dropped", [])):
                weakening.append({"kind": "preservation_hard_checks_dropped", "reference_dropped": len(ref_pres.get("dropped", [])), "candidate_dropped": len(cand_pres.get("dropped", []))})
        if weakening:
            reference_regressions.append({"id": iid, "changes": weakening})
        expected_by = label.get("expected_by_ruleset")
        if not isinstance(expected_by, dict):
            expected_by = {PRIMARY_RULESET: label.get("expected_findings", [])}
        # miss list: expected rules not predicted, and predicted extra rules (primary only)
        misses: list[str] = []
        exp_primary = set(expected_by.get(PRIMARY_RULESET, []))
        pred_primary = set(_faa_rules(cand_scores.get(PRIMARY_RULESET, {})))
        for r in sorted(exp_primary - pred_primary):
            misses.append(f"missed:{r}")
        for r in sorted(pred_primary - exp_primary):
            misses.append(f"unexpected:{r}")
        if cand_pres is not None and ref_pres is not None and cand_pres.get("status") == "rejected" and ref_pres.get("status") == "rejected":
            key = "ok"
        record = {
            "id": iid,
            "rights_tier": "snapshot",
            "split": raw_item.get("split"),
            "genre": raw_item.get("genre"),
            "language": raw_item.get("language"),
            "profile": "none",
            "authority_role": raw_item.get("authority_role"),
            "mutation_parent": parent_id,
            "mutation_type": raw_item.get("mutation_type"),
            "label_status": raw_item.get("label_status"),
            "expected_findings": label.get("expected_findings", []),
            "expected_by_ruleset": expected_by,
            "candidate": cand_scores,
            "reference": ref_scores,
            "candidate_preservation": cand_pres,
            "reference_preservation": ref_pres,
            "bars": bars,
            "misses": misses,
            "reference_weakening": weakening,
            "critical_false_pass": False,
        }
        # critical false pass flag for primary (and any ruleset where verified)
        if raw_item.get("mutation_type") in CRITICAL_MUTATIONS and cand_pres is not None:
            cand_verified = cand_pres.get("status") == "verified"
            record["critical_false_pass"] = bool(cand_verified)
        # canaries
        mtype = raw_item.get("mutation_type")
        if mtype in ("canary_good", "canary_bad"):
            faa = cand_scores.get(PRIMARY_RULESET, {})
            faa_passed = _passed(faa, bars[PRIMARY_RULESET])
            pres_status = (cand_pres or {}).get("status", "not_applicable")
            if mtype == "canary_good":
                ok = faa_passed and (cand_pres is None or pres_status == "verified") and not [_f for _f in _faa_rules(faa) if _f not in set(expected_by.get(PRIMARY_RULESET, []))]
                detail = "known-good canary must pass the bar with verified preservation and no unexpected primary findings"
            else:
                ok = (not faa_passed) or pres_status != "verified"
                # bad canary specifically must be rejected by preservation when it is a rewrite fixture
                if cand_pres is not None:
                    ok = pres_status == "rejected"
                detail = "known-bad canary must be rejected (rejected preservation or below bar); acceptance as verified is a broken canary"
            canary_results.append({"id": iid, "kind": mtype, "passed": bool(ok), "candidate_score": faa.get("score"), "candidate_preservation": pres_status, "detail": detail})
            record["canary"] = {"kind": mtype, "passed": bool(ok)}
        item_records.append(record)
        elapsed = time.monotonic() - item_started
        if elapsed > per_item_timeout:
            v.error("per_item_timeout", f"item {iid} exceeded per-item timeout ({elapsed:.2f}s > {per_item_timeout}s)", item=iid)
        if time.monotonic() - started_wall > overall_timeout:
            v.error("runtime_timeout", f"replay exceeded overall timeout of {overall_timeout}s")
            break
    if v.errors:
        report = {
            "schema_version": "1.0", "status": "fail", "exit_code": 1, "valid": False, "mode": "replay",
            "provenance": provenance, "errors": v.errors, "warnings": v.warnings, "gates": [],
            "notes": ["Evaluation failed closed during scoring/validation."],
        }
        if output_dir is not None:
            report["report_paths"] = _write_reports(output_dir, report)
        return report
    split_values = ("test",)
    # Full item records need findings for aggregation (compact output strips them later)
    full_records = []
    for rec in item_records:
        full_records.append(rec)
    metrics: dict[str, Any] = {"primary_ruleset": PRIMARY_RULESET}
    metrics["clean_positive"] = {"test": {}, "all_splits": {}, "by_genre_test": {}, "by_ruleset_test": {}}
    metrics["defect_detection"] = {"test": {}, "all_splits": {}, "by_genre_test": {}, "by_ruleset_test": {}}
    metrics["critical_false_pass"] = {"test": {}, "all_splits": {}, "by_genre_test": {}, "by_ruleset_test": {}}
    for b in BUNDLES:
        metrics["clean_positive"]["test"][b] = _aggregate_clean_positive(item_records, b, "test")
        metrics["defect_detection"]["test"][b] = _aggregate_defect_detection(item_records, b, "test")
        metrics["critical_false_pass"]["test"][b] = _aggregate_critical_false_pass(item_records, b, "test")
        all_cp = _aggregate_clean_positive(item_records, b, "test")
        all_dd = _aggregate_defect_detection(item_records, b, "test")
        all_cf = _aggregate_critical_false_pass(item_records, b, "test")
        for split_name in ("dev", "calibration"):
            pass
        metrics["clean_positive"]["all_splits"][b] = {
            **all_cp,
            "note": "all_splits aggregations are reported per split in `by_split`",
            "by_split": {s: _aggregate_clean_positive(item_records, b, s) for s in SPLITS},
        }
        metrics["defect_detection"]["all_splits"][b] = {
            **all_dd,
            "by_split": {s: _aggregate_defect_detection(item_records, b, s) for s in SPLITS},
        }
        metrics["critical_false_pass"]["all_splits"][b] = {
            **all_cf,
            "by_split": {s: _aggregate_critical_false_pass(item_records, b, s) for s in SPLITS},
        }
    # by genre test
    genres_present = sorted({rec["genre"] for rec in item_records if rec.get("genre")})
    for genre in genres_present:
        g_records = [r for r in item_records if r["genre"] == genre]
        metrics["clean_positive"]["by_genre_test"][genre] = {b: _aggregate_clean_positive(g_records, b, "test") for b in BUNDLES}
        metrics["defect_detection"]["by_genre_test"][genre] = {b: _aggregate_defect_detection(g_records, b, "test") for b in BUNDLES}
        metrics["critical_false_pass"]["by_genre_test"][genre] = {b: _aggregate_critical_false_pass(g_records, b, "test") for b in BUNDLES}
    for b in BUNDLES:
        metrics["clean_positive"]["by_ruleset_test"][b] = metrics["clean_positive"]["test"][b]
        metrics["defect_detection"]["by_ruleset_test"][b] = metrics["defect_detection"]["test"][b]
        metrics["critical_false_pass"]["by_ruleset_test"][b] = metrics["critical_false_pass"]["test"][b]
    # by language / profile test (and insufficient slices)
    languages_present = sorted({rec["language"] for rec in item_records if rec.get("language")})
    profiles_present = ["none"]
    metrics["by_language_test"] = {}
    for lang in sorted(set(languages_present) | {"de"}):
        l_records = [r for r in item_records if r.get("language") == lang]
        metrics["by_language_test"][lang] = {b: _aggregate_clean_positive(l_records, b, "test") for b in BUNDLES}
    metrics["by_profile_test"] = {"none": {b: _aggregate_clean_positive(item_records, b, "test") for b in BUNDLES}}
    # agreement
    assessed_ids = [rec["id"] for rec in item_records]
    agreement = _agreement_summary(labels, assessed_ids, config)
    metrics["agreement"] = agreement
    metrics["semantic_guard"] = {
        "status": "not_enabled", "enabled": False, "coverage": None, "flagged": 0, "abstentions": 0,
        "label_agreement": None, "denominator": 0,
        "note": "Advisory semantic guard is off by default (R-33 belongs to a later path); not run in replay.",
    }
    metrics["grammar_terminology"] = {
        "status": "not_enabled", "enabled": False, "seeded_defects": 0, "found": 0, "false_findings": 0,
        "recall": None, "false_positives_per_1000_words": None, "denominator": 0,
        "note": "Separate local grammar/terminology pass is off by default (R-34 belongs to a later path).",
    }
    metrics["rewrite_rubric"] = {
        "status": "not_enabled", "enabled": False, "paired_items": 0, "mean_difference": None, "ci95": [None, None],
        "denominator": 0, "note": "No stored live rewrite candidates exist for replay; clarity_ordinal labels are diagnostic only.",
    }
    metrics["ranker_human_agreement"] = {
        "status": "not_enabled", "enabled": False, "paired_items": 0, "agreement": None, "floor": None,
        "denominator": 0, "note": "Candidate ranking is not enabled.",
    }
    metrics["latency_and_cost"] = {
        "status": "not_applicable_replay", "mode": "replay", "model_calls": 0, "tokens": 0, "cost_usd": 0.0,
        "latency_ms": None, "denominator": len(item_records),
        "note": "Deterministic replay makes no model calls and spends no tokens or dollars; live latency/token/cost reported in timestamped live provenance.",
    }
    metrics["reference_comparison"] = {
        "reference_commit": provenance["reference_commit"],
        "items_compared": len(item_records),
        "rulesets_compared": list(BUNDLES),
        "regressions": reference_regressions,
        "weakened": bool(reference_regressions),
        "identical_or_stricter": not reference_regressions,
    }
    metrics["canaries"] = canary_results
    # Gates
    gates: list[dict[str, Any]] = []
    def add_gate(gid: str, observed: Any, operator: str, threshold: Any, passed: bool, *, critical: bool = False) -> None:
        gates.append({"id": gid, "observed": observed, "operator": operator, "threshold": threshold, "passed": bool(passed), "critical": critical})
    add_gate("corpus_integrity", "pass", "==", "pass", True)
    add_gate("test_freeze_integrity", "pass", "==", "pass", True)
    cp = metrics["clean_positive"]["test"][PRIMARY_RULESET]
    dd = metrics["defect_detection"]["test"][PRIMARY_RULESET]
    cf = metrics["critical_false_pass"]["test"][PRIMARY_RULESET]
    floors = config.get("floors", {})
    ceilings = config.get("ceilings", {})
    def floor_min(key: str, default: float) -> float:
        entry = floors.get(key, {})
        return float(entry.get("min", default)) if isinstance(entry, dict) else float(default)
    def ceiling_max(key: str, default: float) -> float:
        entry = ceilings.get(key, {})
        return float(entry.get("max", default)) if isinstance(entry, dict) else float(default)
    cp_floor = floor_min("clean_positive_pass_rate", 0.80)
    fp_ceil = ceiling_max("clean_positive_false_positives_per_1000_words", 30.0)
    rec_floor = floor_min("defect_detection_recall", 0.85)
    prec_floor = floor_min("defect_detection_precision", 0.75)
    f1_floor = floor_min("defect_detection_f1", 0.85)
    cf_ceil = ceiling_max("critical_false_pass_rate", 0.0)
    cp_rate = cp["pass_rate"]["rate"]
    fp_rate = cp["false_positives_per_1000_words"]["rate"]
    rec_rate = dd["recall"]["rate"]
    prec_rate = dd["precision"]["rate"]
    f1_rate = dd["f1"]["rate"]
    cf_rate = cf["rate"]["rate"]
    min_test_overall = int(config.get("slices", {}).get("overall", {}).get("min_assessed_test_items", 20))
    add_gate("overall_min_assessed_test_items", len([r for r in item_records if r["split"] == "test"]), ">=", min_test_overall, len([r for r in item_records if r["split"] == "test"]) >= min_test_overall)
    add_gate("clean_positive_pass_rate", cp_rate, ">=", cp_floor, cp_rate is not None and cp_rate >= cp_floor)
    add_gate("clean_positive_false_positives_per_1000_words", fp_rate, "<=", fp_ceil, fp_rate is not None and fp_rate <= fp_ceil)
    add_gate("defect_detection_recall", rec_rate, ">=", rec_floor, rec_rate is not None and rec_rate >= rec_floor)
    add_gate("defect_detection_precision", prec_rate, ">=", prec_floor, prec_rate is not None and prec_rate >= prec_floor)
    add_gate("defect_detection_f1", f1_rate, ">=", f1_floor, f1_rate is not None and f1_rate >= f1_floor)
    add_gate("critical_false_pass_rate", cf_rate, "<=", cf_ceil, cf_rate is not None and cf_rate <= cf_ceil, critical=True)
    for fam, a in agreement.items():
        add_gate(f"agreement_{fam}", a["value"], ">=", a["floor"], a["passed"])
    good_canaries = [c for c in canary_results if c["kind"] == "canary_good"]
    bad_canaries = [c for c in canary_results if c["kind"] == "canary_bad"]
    add_gate("canary_known_good", bool(good_canaries) and all(c["passed"] for c in good_canaries), "==", True, bool(good_canaries) and all(c["passed"] for c in good_canaries), critical=True)
    add_gate("canary_known_bad", bool(bad_canaries) and all(c["passed"] for c in bad_canaries), "==", True, bool(bad_canaries) and all(c["passed"] for c in bad_canaries), critical=True)
    add_gate("reference_no_weakening", len(reference_regressions), "==", 0, not reference_regressions, critical=True)
    # slices
    min_items = int(config.get("slices", {}).get("overall", {}).get("min_assessed_test_items", 20))
    slices: list[dict[str, Any]] = []
    test_records = [rec for rec in item_records if rec["split"] == "test"]
    def slice_gate_decision(assessed: int, summary: dict[str, Any], gated: bool) -> str:
        if assessed < min_items:
            return "inconclusive: no promotion"
        if not gated:
            return "diagnostic"
        # gates evaluated for slice using same floors/ceilings
        ok = True
        c = summary["clean_positive"]; d = summary["defect_detection"]; k = summary["critical_false_pass"]
        ok &= c["pass_rate"]["rate"] is not None and c["pass_rate"]["rate"] >= cp_floor
        ok &= c["false_positives_per_1000_words"]["rate"] is not None and c["false_positives_per_1000_words"]["rate"] <= fp_ceil
        ok &= d["recall"]["rate"] is not None and d["recall"]["rate"] >= rec_floor
        ok &= d["precision"]["rate"] is not None and d["precision"]["rate"] >= prec_floor
        ok &= d["f1"]["rate"] is not None and d["f1"]["rate"] >= f1_floor
        ok &= k["rate"]["rate"] is not None and k["rate"]["rate"] <= cf_ceil
        return "pass" if ok else "fail"
    overall_summary = {
        "clean_positive": cp,
        "defect_detection": dd,
        "critical_false_pass": cf,
    }
    slices.append({
        "slice_type": "overall", "key": "all", "ruleset": PRIMARY_RULESET,
        "assessed_test_items": len(test_records), "min_test_items": min_items,
        "gated": True, "decision": slice_gate_decision(len(test_records), overall_summary, True),
        "summary": overall_summary,
    })
    for genre in GENRES:
        g_records = [r for r in test_records if r["genre"] == genre]
        g_summary = {
            "clean_positive": metrics["clean_positive"]["by_genre_test"].get(genre, {}).get(PRIMARY_RULESET),
            "defect_detection": metrics["defect_detection"]["by_genre_test"].get(genre, {}).get(PRIMARY_RULESET),
            "critical_false_pass": metrics["critical_false_pass"]["by_genre_test"].get(genre, {}).get(PRIMARY_RULESET),
        }
        gated = bool(config.get("slices", {}).get("genre", {}).get("gated", False))
        slices.append({
            "slice_type": "genre", "key": genre, "ruleset": PRIMARY_RULESET,
            "assessed_test_items": len(g_records), "min_test_items": min_items,
            "gated": gated, "decision": slice_gate_decision(len(g_records), g_summary, gated),
            "reason": "fewer than 20 assessed test items; per-genre results stay diagnostic" if len(g_records) < min_items else None,
            "summary": g_summary,
        })
    gated_rulesets = set(config.get("slices", {}).get("ruleset", {}).get("gated_rulesets", config.get("gated_rulesets", [PRIMARY_RULESET])))
    for b in BUNDLES:
        b_summary = {
            "clean_positive": metrics["clean_positive"]["test"][b],
            "defect_detection": metrics["defect_detection"]["test"][b],
            "critical_false_pass": metrics["critical_false_pass"]["test"][b],
        }
        gated = b in gated_rulesets
        slices.append({
            "slice_type": "ruleset", "key": b, "ruleset": b,
            "assessed_test_items": len(test_records), "min_test_items": min_items,
            "gated": gated, "decision": slice_gate_decision(len(test_records), b_summary, gated) if gated else ("inconclusive: no promotion" if len(test_records) < min_items else "diagnostic"),
            "summary": b_summary,
        })
    for lang in sorted(set(languages_present) | {"de"}):
        l_records = [r for r in test_records if r.get("language") == lang]
        l_summary = {
            "clean_positive": metrics["by_language_test"][lang][PRIMARY_RULESET],
            "defect_detection": _aggregate_defect_detection([r for r in item_records if r.get("language") == lang], PRIMARY_RULESET, "test"),
            "critical_false_pass": _aggregate_critical_false_pass([r for r in item_records if r.get("language") == lang], PRIMARY_RULESET, "test"),
        }
        gated = bool(config.get("slices", {}).get("language", {}).get("gated", False))
        slices.append({
            "slice_type": "language", "key": lang, "ruleset": PRIMARY_RULESET,
            "assessed_test_items": len(l_records), "min_test_items": min_items,
            "gated": gated, "decision": slice_gate_decision(len(l_records), l_summary, gated),
            "reason": "no assessed test items in this language" if not l_records else ("fewer than 20 assessed test items" if len(l_records) < min_items else None),
            "summary": l_summary,
        })
    for profile in ("none",):
        p_records = test_records
        slices.append({
            "slice_type": "profile", "key": profile, "ruleset": PRIMARY_RULESET,
            "assessed_test_items": len(p_records), "min_test_items": min_items,
            "gated": bool(config.get("slices", {}).get("profile", {}).get("gated", False)),
            "decision": slice_gate_decision(len(p_records), overall_summary, bool(config.get("slices", {}).get("profile", {}).get("gated", False))),
            "summary": overall_summary,
        })
    slices.append({
        "slice_type": "profile", "key": "security-incident", "ruleset": PRIMARY_RULESET,
        "assessed_test_items": 0, "min_test_items": min_items, "gated": False,
        "decision": "inconclusive: no promotion", "reason": "profile not enabled in replay; 0 assessed test items",
    })
    # gates fail => exit non-zero
    all_gates_pass = all(g["passed"] for g in gates)
    exit_code = 0 if all_gates_pass else 1
    status = "pass" if all_gates_pass else "fail"
    # compact per-item output for report
    compact_items: list[dict[str, Any]] = []
    for rec in item_records:
        c = {b: _compact_result(rec["candidate"][b], rec["bars"][b]) for b in BUNDLES}
        r = {b: _compact_result(rec["reference"][b], rec["bars"][b]) for b in BUNDLES}
        compact_items.append({
            "id": rec["id"], "rights_tier": rec["rights_tier"], "split": rec["split"], "genre": rec["genre"],
            "language": rec["language"], "profile": rec["profile"], "authority_role": rec["authority_role"],
            "mutation_parent": rec["mutation_parent"], "mutation_type": rec["mutation_type"],
            "label_status": rec["label_status"], "expected_findings": rec["expected_findings"],
            "candidate": c, "reference": r,
            "candidate_preservation": rec["candidate_preservation"],
            "reference_preservation": rec["reference_preservation"],
            "critical_false_pass": rec["critical_false_pass"],
            "misses": rec["misses"],
            "reference_weakening": rec["reference_weakening"],
            "canary": rec.get("canary"),
            "claims": [
                {"verdict": cl.get("verdict"), "claim": cl.get("claim")}
                for cl in (labels.get(rec["id"], {}).get("material_claims", []) or [])
            ],
        })
    compact_items.extend(link_records)
    # sort items: snapshots by id then link_only
    compact_items.sort(key=lambda x: (1 if x.get("rights_tier") == "link_only" else 0, x.get("genre") or "", x["id"]))
    # metrics output: strip duplicate huge nested item lists? Keep counts + item ids in summaries; detailed per-item above.
    def _slim_metric(summary: dict[str, Any]) -> dict[str, Any]:
        out = {}
        for k, val in summary.items():
            if k == "items":
                out["item_ids"] = [it.get("id") for it in val]
            elif k == "by_split":
                out["by_split"] = {s: _slim_metric(v) for s, v in val.items()}
            else:
                out[k] = val
        return out
    metrics_out = {
        "primary_ruleset": PRIMARY_RULESET,
        "clean_positive": {
            "test": {b: _slim_metric(v) for b, v in metrics["clean_positive"]["test"].items()},
            "all_splits": {b: _slim_metric(v) for b, v in metrics["clean_positive"]["all_splits"].items()},
            "by_genre_test": {g: {b: _slim_metric(v) for b, v in d.items()} for g, d in metrics["clean_positive"]["by_genre_test"].items()},
            "by_ruleset_test": {b: _slim_metric(v) for b, v in metrics["clean_positive"]["by_ruleset_test"].items()},
        },
        "defect_detection": {
            "test": {b: _slim_metric(v) for b, v in metrics["defect_detection"]["test"].items()},
            "all_splits": {b: _slim_metric(v) for b, v in metrics["defect_detection"]["all_splits"].items()},
            "by_genre_test": {g: {b: _slim_metric(v) for b, v in d.items()} for g, d in metrics["defect_detection"]["by_genre_test"].items()},
            "by_ruleset_test": {b: _slim_metric(v) for b, v in metrics["defect_detection"]["by_ruleset_test"].items()},
        },
        "critical_false_pass": {
            "test": {b: _slim_metric(v) for b, v in metrics["critical_false_pass"]["test"].items()},
            "all_splits": {b: _slim_metric(v) for b, v in metrics["critical_false_pass"]["all_splits"].items()},
            "by_genre_test": {g: {b: _slim_metric(v) for b, v in d.items()} for g, d in metrics["critical_false_pass"]["by_genre_test"].items()},
            "by_ruleset_test": {b: _slim_metric(v) for b, v in metrics["critical_false_pass"]["by_ruleset_test"].items()},
        },
        "by_genre_test": {
            g: {
                b: {
                    "clean_positive": _slim_metric(metrics["clean_positive"]["by_genre_test"][g][b]),
                    "defect_detection": _slim_metric(metrics["defect_detection"]["by_genre_test"][g][b]),
                    "critical_false_pass": _slim_metric(metrics["critical_false_pass"]["by_genre_test"][g][b]),
                } for b in BUNDLES
            } for g in metrics["clean_positive"]["by_genre_test"]
        },
        "by_ruleset_test": {
            b: {
                "clean_positive": _slim_metric(metrics["clean_positive"]["test"][b]),
                "defect_detection": _slim_metric(metrics["defect_detection"]["test"][b]),
                "critical_false_pass": _slim_metric(metrics["critical_false_pass"]["test"][b]),
            } for b in BUNDLES
        },
        "by_language_test": {lang: {b: _slim_metric(v) for b, v in d.items()} for lang, d in metrics["by_language_test"].items()},
        "by_profile_test": {prof: {b: _slim_metric(v) for b, v in d.items()} for prof, d in metrics["by_profile_test"].items()},
        "agreement": agreement,
        "semantic_guard": metrics["semantic_guard"],
        "grammar_terminology": metrics["grammar_terminology"],
        "rewrite_rubric": metrics["rewrite_rubric"],
        "ranker_human_agreement": metrics["ranker_human_agreement"],
        "latency_and_cost": metrics["latency_and_cost"],
        "reference_comparison": metrics["reference_comparison"],
        "canaries": canary_results,
    }
    # slim slices summary
    def _slim_anything(value: Any) -> Any:
        if isinstance(value, dict):
            if "items" in value and isinstance(value["items"], list):
                value = dict(value)
                value["item_ids"] = [it.get("id") if isinstance(it, dict) else it for it in value.pop("items")]
            return {k: _slim_anything(v) for k, v in value.items()}
        if isinstance(value, list):
            return [_slim_anything(v) for v in value]
        return value
    slim_slices = [_slim_anything(dict(sl)) for sl in slices]
    report = {
        "schema_version": "1.0",
        "status": status,
        "exit_code": exit_code,
        "passed": exit_code == 0,
        "ok": exit_code == 0,
        "valid": True,
        "mode": "replay",
        "deterministic": True,
        "provenance": provenance,
        "corpus_integrity": {
            "manifest_items": len(items),
            "snapshot_items": sum(1 for i in items if isinstance(i, dict) and i.get("rights_tier") == "snapshot"),
            "base_snapshot_items": sum(1 for i in items if isinstance(i, dict) and i.get("rights_tier") == "snapshot" and i.get("mutation_parent") is None),
            "derived_fixture_items": sum(1 for i in items if isinstance(i, dict) and i.get("mutation_parent") is not None),
            "link_only_items": sum(1 for i in items if isinstance(i, dict) and i.get("rights_tier") == "link_only"),
            "valid_items": len(items),
            "validity_ratio": 1.0,
            "valid": True,
            "test_items": len(test_records),
            "assessed_items": len(item_records),
            "excluded_link_only": len(link_records),
        },
        "gates": gates,
        "metrics": metrics_out,
        "slices": slim_slices,
        "items": compact_items,
        "errors": [],
        "warnings": v.warnings,
        "notes": [
            "Replay mode is offline and deterministic: no network, no model calls, no credentials.",
            "Replay cannot qualify a generative model, prompt, or ranking change; live acceptance with blinded human pairs is required for that.",
            "Per-genre slices with fewer than 20 assessed test items report 'inconclusive: no promotion' and cannot drive a gate decision.",
            "Only snapshot items with derivative rights supply gated metrics; link_only items report not_assessed and are excluded from every gated metric.",
            "Labels in this seed corpus were constructed with agent-assisted deterministic annotation; independent trained human rater verification remains a documented gap in DATASHEET.md.",
        ],
    }
    if output_dir is not None:
        report["report_paths"] = _write_reports(output_dir, report)
    return report


def run_eval_sync(manifest_path: str | Path | None = None, corpus_root: str | Path | None = None,
                  config_path: str | Path | None = None, mode: str = "replay",
                  output_dir: str | Path | None = None) -> dict[str, Any]:
    """Synchronous helper for scripts and tests."""
    return asyncio.run(run_eval(manifest_path=manifest_path, corpus_root=corpus_root,
                               config_path=config_path, mode=mode, output_dir=output_dir))


# ---------------------------------------------------------------------------
# Takedown / canary rotation support


def _rotate_active_canaries(corpus_root: Path, manifest: dict[str, Any], reason: str,
                            config_path: Path, freeze: dict[str, Any]) -> list[dict[str, Any]]:
    rotations_path = corpus_root / "rotations.json"
    rotations = _load_json(rotations_path)
    rotation_records = rotations.setdefault("rotations", [])
    generation = int(rotations.get("generation", 1)) + 1
    rotations["generation"] = generation
    rotations["corpus_version"] = manifest.get("corpus_version")
    records: list[dict[str, Any]] = []
    for item in manifest.get("items", []):
        if item.get("mutation_type") not in ("canary_good", "canary_bad"):
            continue
        old_sha = item["content_sha256"]
        snap = corpus_root / item["snapshot_path"]
        old_bytes = snap.read_bytes()
        marker = f"<!-- canary-rotation-{generation} -->\n".encode("utf-8")
        new_bytes = old_bytes + (b"" if old_bytes.endswith(b"\n") else b"\n") + marker
        snap.write_bytes(new_bytes)
        normalized_rel = item.get("normalized_path")
        if normalized_rel:
            norm = new_bytes.decode("utf-8")
            # comments are masked by the parser; keep normalized text identical to raw text transform
            spec = importlib.util.spec_from_file_location("pld_takedown_transform", corpus_root / "transform.py")
            T = importlib.util.module_from_spec(spec); spec.loader.exec_module(T)
            norm = T.transform(new_bytes, "text-normalize-v1")
            (corpus_root / normalized_rel).write_text(norm, encoding="utf-8")
            item["normalized_sha256"] = _sha256_bytes(norm.encode("utf-8"))
        item["content_sha256"] = _sha256_bytes(new_bytes)
        # update canary copy
        canary_copy = corpus_root / "canaries" / f"{item['id']}.md"
        if canary_copy.parent.is_dir():
            canary_copy.write_bytes(new_bytes)
        label_path = corpus_root / item["labels_path"]
        if label_path.is_file():
            label = _load_json(label_path)
            label["item_content_sha256"] = item["content_sha256"]
            if label.get("content_sha256") == old_sha:
                label["content_sha256"] = item["content_sha256"]
            label_path.write_text(json.dumps(label, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
            item["labels_sha256"] = _sha256_file(label_path)
        record = {
            "rotation_id": f"rot-{len(rotation_records) + 1:04d}",
            "canary_id": item["id"],
            "canary_kind": "known_good" if item["mutation_type"] == "canary_good" else "known_bad",
            "reason": reason,
            "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "recorded_by": "corpus_owner",
            "retired_sha256": old_sha,
            "replacement_id": item["id"],
            "replacement_sha256": item["content_sha256"],
            "replacement_generation": generation,
            "tombstone_path": f"tombstones/{item['id']}-gen{generation - 1}.json",
        }
        rotation_records.append(record)
        records.append(record)
        tomb = {
            "tombstone_version": "1.0", "item_id": f"{item['id']}-gen{generation - 1}",
            "kind": "canary_rotation", "reason": reason, "content_sha256": old_sha,
            "removed_at": record["recorded_at"], "replacement_id": item["id"],
            "replacement_content_sha256": item["content_sha256"], "rotation_id": record["rotation_id"],
        }
        (corpus_root / "tombstones" / f"{item['id']}-gen{generation - 1}.json").write_text(
            json.dumps(tomb, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    rotations_path.write_text(json.dumps(rotations, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    return records


def apply_takedown(corpus_root: str | Path, item_id: str, reason: str, *,
                   manifest_path: str | Path | None = None, config_path: str | Path | None = None,
                   replacement: dict[str, Any] | None = None, dry_run: bool = True) -> dict[str, Any]:
    """Apply a takedown or correction to a corpus copy (dry_run records the action).

    The removed item gets a tombstone, exposed canaries are rotated, the manifest
    version is bumped, a new test_freeze.json is written, and prior baselines are
    marked invalidated.  Test-split removals require a same-genre pre-registered
    replacement with a recorded baseline.
    """
    corpus_root = Path(corpus_root)
    manifest_path = Path(manifest_path) if manifest_path is not None else corpus_root / "manifest.json"
    config_path = Path(config_path) if config_path is not None else corpus_root.parent / "thresholds.json"
    manifest = _load_json(manifest_path)
    items = manifest.get("items", [])
    target = next((i for i in items if isinstance(i, dict) and i.get("id") == item_id), None)
    if target is None:
        return {"ok": False, "error": "item_not_found", "item_id": item_id}
    if target.get("split") == "test":
        if not replacement:
            return {"ok": False, "error": "test_rotation_requires_replacement", "item_id": item_id,
                    "message": "A test-split takedown requires a same-genre pre-registered replacement with a baseline."}
        if replacement.get("genre") != target.get("genre"):
            return {"ok": False, "error": "replacement_genre_mismatch", "item_id": item_id}
        if not replacement.get("pre_registered") or not replacement.get("baseline_record"):
            return {"ok": False, "error": "replacement_not_pre_registered", "item_id": item_id}
    old_freeze = _load_json(corpus_root / "test_freeze.json")
    old_version = str(manifest.get("corpus_version", "2026.12.22"))
    parts = old_version.split(".")
    try:
        parts[-1] = str(int(parts[-1]) + 1)
    except ValueError:
        parts.append("1")
    new_version = ".".join(parts)
    tombstone = {
        "tombstone_version": "1.0",
        "item_id": item_id,
        "kind": "takedown",
        "reason": reason,
        "dry_run": bool(dry_run),
        "content_sha256": target.get("content_sha256"),
        "labels_sha256": target.get("labels_sha256"),
        "removed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "manifest_version_before": old_version,
        "manifest_version_after": new_version,
        "recorded_by": "corpus_owner",
    }
    tomb_path = corpus_root / "tombstones" / f"{item_id}.json"
    tomb_path.write_text(json.dumps(tombstone, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    new_items = [i for i in items if not (isinstance(i, dict) and i.get("id") == item_id)]
    if replacement:
        new_items.append(replacement)
    manifest["items"] = new_items
    manifest["corpus_version"] = new_version
    # A takedown or correction rotates exposed canaries and records both hashes.
    rotation_records: list[dict[str, Any]] = _rotate_active_canaries(corpus_root, manifest, reason, config_path, old_freeze)
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=False, ensure_ascii=False) + "\n", encoding="utf-8")
    (corpus_root / "ATTRIBUTIONS.md").write_text(generate_attributions(manifest), encoding="utf-8")
    new_freeze = compute_test_freeze(
        manifest, corpus_root, config_path,
        freeze_version=int(old_freeze.get("freeze_version", 1)) + 1,
        invalidated_baselines=list(old_freeze.get("invalidated_baselines", [])) + [old_freeze.get("test_manifest_slice_sha256")],
        rotation_generation=int(old_freeze.get("rotation_generation", 1)) + (1 if rotation_records else 0),
        frozen_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    )
    new_freeze["frozen_at"] = old_freeze.get("frozen_at")
    (corpus_root / "test_freeze.json").write_text(json.dumps(new_freeze, indent=2, sort_keys=False, ensure_ascii=False) + "\n", encoding="utf-8")
    return {
        "ok": True, "dry_run": bool(dry_run), "item_id": item_id, "tombstone": str(tomb_path),
        "manifest_version_before": old_version, "manifest_version_after": new_version,
        "rotations": rotation_records, "freeze_version": new_freeze["freeze_version"],
        "invalidated_baselines": new_freeze["invalidated_baselines"],
    }


# ---------------------------------------------------------------------------
# Threshold-change / PR policy helper (R-31)


def check_threshold_change_policy(changed_paths: list[str] | tuple[str, ...], *,
                                  initial_gate: bool = False) -> dict[str, Any]:
    """Reject threshold/stopping-rule/baseline changes bundled with code/scorer/model/prompt.

    A threshold change must land in its own pull request that touches no scorer,
    model, prompt, rubric, or code file.  An initial gate run also requires a
    named owner and derivation rationale in evals/thresholds.json (validated by
    ``_validate_config``).  Returns a structured verdict; ``ok`` is False for a
    bundled change.
    """
    paths = [re.sub(r"^\./", "", str(p).replace("\\", "/")) for p in changed_paths]
    threshold_paths = {"evals/thresholds.json"}
    changed_thresholds = any(p in threshold_paths or p.endswith("/thresholds.json") for p in paths)
    baseline_changed = any(p.startswith("evals/reference/") for p in paths)
    if not changed_thresholds and not baseline_changed:
        return {"ok": True, "threshold_changed": False, "baseline_changed": False,
                "initial_gate": initial_gate, "violations": []}
    forbidden_prefixes = (
        "src/", "scripts/", "deploy/", "evals/reference/", "evals/corpus/rubrics/",
        "evals/runs/", "tests/", "profiles/", "evals/corpus/labels/",
    )
    forbidden_exact = {"evals/corpus/test_freeze.json", "evals/corpus/manifest.json", "pyproject.toml"}
    forbidden_suffixes = (".py", ".sh", ".js", ".ts", ".mjs", ".cjs", ".yaml", ".yml", ".toml", ".lock", ".jsonl")
    violations = []
    for p in paths:
        if p in threshold_paths:
            continue
        if baseline_changed and not changed_thresholds and p.startswith("evals/reference/"):
            continue
        if changed_thresholds and p.startswith("evals/reference/"):
            violations.append(p)
            continue
        if p in forbidden_exact or p.startswith(forbidden_prefixes) or p.endswith(forbidden_suffixes):
            violations.append(p)
    return {"ok": not violations, "threshold_changed": changed_thresholds, "initial_gate": initial_gate,
            "baseline_changed": baseline_changed,
            "violations": sorted(set(violations)),
            "reason": "thresholds, stopping rules, or baseline must land in a separate PR with no code, scorer, model, prompt, or rubric change" if violations else "threshold-only change"}


validate_threshold_pr = check_threshold_change_policy


# ---------------------------------------------------------------------------
# CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="plain-language-desk eval", description="Offline replay evaluation for the Plain-Language Desk public corpus.")
    parser.add_argument("--manifest", default=None, help="path to corpus manifest.json")
    parser.add_argument("--corpus-root", dest="corpus_root", default=None, help="path to corpus root (defaults to manifest directory)")
    parser.add_argument("--config", default=None, help="path to gate config thresholds.json")
    parser.add_argument("--mode", choices=("replay", "live"), default="replay")
    parser.add_argument("--output-dir", dest="output_dir", default=None, help="directory for deterministic JSON and Markdown reports")
    parser.add_argument("--json", action="store_true", help="print the full JSON report to stdout")
    parser.add_argument("--takedown-dry-run", dest="takedown_dry_run", default=None, help="takedown an item in an explicitly supplied corpus copy and record tombstone/rotation/freeze")
    parser.add_argument("--reason", default="takedown dry run", help="reason recorded for a takedown")
    parser.add_argument("takedown_item", nargs="?", default=None, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    # allow being called as `... evals eval --mode replay` from a parent CLI helper
    if args.takedown_item == "eval":
        args.takedown_item = None
    if args.takedown_dry_run:
        croot = Path(args.corpus_root) if args.corpus_root else Path(args.manifest).parent if args.manifest else DEFAULT_CORPUS_ROOT
        cfg = Path(args.config) if args.config else EVALS_DIR / "thresholds.json"
        mp = Path(args.manifest) if args.manifest else croot / "manifest.json"
        out = apply_takedown(croot, args.takedown_dry_run, args.reason, manifest_path=mp, config_path=cfg, dry_run=True)
        print(json.dumps(out, sort_keys=True, ensure_ascii=False))
        return 0 if out.get("ok") else 1
    output_dir = args.output_dir
    if output_dir is None and args.mode == "replay":
        output_dir = str(EVALS_DIR / "reports" / "replay")
    result = asyncio.run(run_eval(manifest_path=args.manifest, corpus_root=args.corpus_root,
                                  config_path=args.config, mode=args.mode,
                                  output_dir=output_dir if (output_dir or args.mode == "live") else None))
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False))
    else:
        print(f"eval mode={result.get('mode')} status={result.get('status')} exit_code={result.get('exit_code')}")
        for err in result.get("errors", [])[:20]:
            print(f"ERROR {err.get('code')}: {err.get('message')}", file=sys.stderr)
        if result.get("report_paths"):
            print(f"report_json={result['report_paths']['json']}")
            print(f"report_markdown={result['report_paths']['markdown']}")
    return int(result.get("exit_code", 1))


run_cli = main
cli_main = main


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
