"""Ruleset bundles: validated config, prompts, integrity manifests, and registry."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

from .scoring_engine import is_supported_language, rule_catalog, validate_rule_catalog_examples

_BUNDLES_DIR = Path(__file__).resolve().parent / "rulesets"
DEFAULT_BUNDLE = "faa-plain-language"
DEFAULT_SCORER = _BUNDLES_DIR / DEFAULT_BUNDLE / "scorer.py"
VALID_MODES = ("minimal", "full")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")


class RulesetError(RuntimeError):
    """A ruleset could not be loaded, validated, or verified."""


class Ruleset:
    """One verified bundle: config, prompts, scorer, scope, and metadata."""

    def __init__(self, path: Path, *, allow_unsigned: bool | None = None):
        self.path = Path(path).resolve()
        cfg_path = self.path / "ruleset.json"
        if not self.path.is_dir() or not cfg_path.is_file():
            raise RulesetError(f"ruleset bundle has no ruleset.json: {self.path}")
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RulesetError(f"invalid ruleset.json: {exc}") from exc
        if not isinstance(cfg, dict):
            raise RulesetError("ruleset.json must be an object")
        required = ("id", "version", "bar", "scorer", "language", "exempt_below_words",
                    "modes", "source", "conformance_scope")
        missing = [key for key in required if key not in cfg]
        if missing:
            raise RulesetError(f"ruleset.json missing fields: {', '.join(missing)}")
        self.id = str(cfg["id"]).strip()
        self.version = str(cfg["version"]).strip()
        if not self.id or not SEMVER_RE.match(self.version):
            raise RulesetError("ruleset id or semantic version is invalid")
        base_bar = cfg["bar"]
        if isinstance(base_bar, bool) or not isinstance(base_bar, int) or not 1 <= base_bar <= 100:
            raise RulesetError("ruleset bar must be an integer from 1 through 100")
        bar_raw = os.environ.get("BAR", "").strip()
        if bar_raw:
            try:
                bar = int(bar_raw)
            except ValueError as exc:
                raise RulesetError("BAR must be an integer from 1 through 100") from exc
            if not 1 <= bar <= 100:
                raise RulesetError("BAR must be an integer from 1 through 100")
            self.bar = bar
        else:
            self.bar = base_bar
        self.base_bar = base_bar
        self.scorer = str(cfg["scorer"]).strip()
        if not self.scorer:
            raise RulesetError("ruleset scorer is required")
        self.language = str(cfg["language"]).strip().lower()
        if not is_supported_language(self.language):
            raise RulesetError(f"unsupported bundle language: {self.language}")
        exempt = cfg["exempt_below_words"]
        if isinstance(exempt, bool) or not isinstance(exempt, int) or exempt < 0:
            raise RulesetError("exempt_below_words must be a non-negative integer")
        self.exempt_below_words = exempt
        modes = cfg["modes"]
        if not isinstance(modes, list) or not modes or any(mode not in VALID_MODES for mode in modes):
            raise RulesetError("ruleset modes must be a subset of minimal and full")
        self.modes = tuple(modes)
        if set(VALID_MODES) - set(self.modes):
            raise RulesetError("shipped ruleset must support minimal and full modes")
        self.source = str(cfg["source"]).strip()
        if not self.source:
            raise RulesetError("ruleset source is required")
        scope = cfg["conformance_scope"]
        if not isinstance(scope, dict) or not all(
            key in scope for key in ("standard", "edition", "mechanical_rules", "excluded", "limits")
        ):
            raise RulesetError("conformance_scope is incomplete")
        if not isinstance(scope["standard"], str) or not isinstance(scope["limits"], str):
            raise RulesetError("conformance_scope standard and limits must be strings")
        if not isinstance(scope["excluded"], list) or not scope["limits"].strip():
            raise RulesetError("conformance_scope excluded must be a list and limits non-empty")
        if isinstance(scope["mechanical_rules"], bool) or not isinstance(scope["mechanical_rules"], int) \
                or scope["mechanical_rules"] < 0:
            raise RulesetError("conformance_scope mechanical_rules must be a non-negative integer")
        self.conformance_scope: dict[str, Any] = scope

        prompt_full = self.path / "rewrite-prompt-full.txt"
        prompt_min = self.path / "rewrite-prompt-minimal.txt"
        for prompt_path in (prompt_full, prompt_min):
            if not prompt_path.is_file():
                raise RulesetError(f"ruleset prompt missing: {prompt_path.name}")
        try:
            self.full_prompt = prompt_full.read_text(encoding="utf-8")
            self.minimal_prompt = prompt_min.read_text(encoding="utf-8")
        except OSError as exc:
            raise RulesetError(f"ruleset prompt unreadable: {exc}") from exc
        if not self.full_prompt.strip() or not self.minimal_prompt.strip():
            raise RulesetError("ruleset prompts must not be empty")

        shipped = self._is_shipped()
        if allow_unsigned is None:
            allow_unsigned = os.environ.get("ALLOW_UNSIGNED_BUNDLES", "") == "1"
        self.integrity = verify_bundle_integrity(self.path, allow_unsigned=allow_unsigned and not shipped)
        if shipped and not self.integrity["verified"]:
            raise RulesetError("shipped ruleset failed integrity verification")

        candidate = self.path / "scorer.py"
        self.scorer_path = candidate if candidate.is_file() else DEFAULT_SCORER
        if not self.scorer_path.is_file():
            raise RulesetError("ruleset scorer script is missing")
        reported = _probe_scorer_version(self.scorer_path, self.bar)
        if reported != self.scorer:
            raise RulesetError(
                f"scorer version mismatch: bundle declares {self.scorer}, scorer reports {reported}"
            )
        all_catalogs = rule_catalog()
        self.catalog = all_catalogs.get(self.id, {})
        if not self.catalog and self.scorer_path == DEFAULT_SCORER:
            self.catalog = all_catalogs.get(DEFAULT_BUNDLE, {})
        if not self.catalog and shipped:
            raise RulesetError(f"ruleset has no rule catalog: {self.id}")
        invalid_examples = validate_rule_catalog_examples(self.catalog)
        if invalid_examples:
            raise RulesetError(
                "rule catalog examples missing or invalid: "
                + ", ".join(sorted(invalid_examples))
            )

    def _is_shipped(self) -> bool:
        try:
            self.path.relative_to(_BUNDLES_DIR.resolve())
            return self.path.parent == _BUNDLES_DIR.resolve()
        except ValueError:
            return False

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"

    def prompt(self, mode: str) -> str:
        if mode not in VALID_MODES:
            raise ValueError(f"mode must be one of {VALID_MODES}, got {mode!r}")
        if mode not in self.modes:
            raise ValueError(f"mode {mode!r} is not supported by ruleset {self.ref}")
        return self.minimal_prompt if mode == "minimal" else self.full_prompt

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "version": self.version,
            "ref": self.ref,
            "bar": self.bar,
            "base_bar": self.base_bar,
            "scorer": self.scorer,
            "language": self.language,
            "languages": [self.language],
            "exempt_below_words": self.exempt_below_words,
            "modes": list(self.modes),
            "source": self.source,
            "conformance_scope": self.conformance_scope,
            "integrity": self.integrity,
            "rules": self.catalog,
        }


def _canonical_manifest_payload(manifest: dict[str, Any]) -> bytes:
    return json.dumps(
        {"bundle_id": manifest["bundle_id"], "version": manifest["version"], "files": manifest["files"]},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _trusted_keys() -> dict[str, str]:
    key_path = os.environ.get("BUNDLE_TRUSTED_KEYS", "").strip()
    path = Path(key_path) if key_path else _BUNDLES_DIR / "trusted_keys.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    keys = data.get("keys") if isinstance(data, dict) else None
    return keys if isinstance(keys, dict) else {}


def verify_bundle_integrity(path: Path, *, allow_unsigned: bool = False) -> dict[str, Any]:
    """Verify hashes and Ed25519 signature when a manifest is present."""
    manifest_path = path / "manifest.json"
    if not manifest_path.is_file():
        if allow_unsigned:
            return {"verified": False, "dev_mode": True, "signing_key": None, "manifest_sha256": None}
        raise RulesetError("ruleset manifest is missing; sign the bundle or set ALLOW_UNSIGNED_BUNDLES=1 for development")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RulesetError(f"invalid ruleset manifest: {exc}") from exc
    if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), dict):
        raise RulesetError("ruleset manifest has invalid shape")
    required = {"ruleset.json", "RULESET.md", "scorer.py",
                "rewrite-prompt-full.txt", "rewrite-prompt-minimal.txt"}
    files = manifest["files"]
    if not required <= set(files):
        raise RulesetError("ruleset manifest is missing required files")
    for relative, digest in files.items():
        if (not isinstance(relative, str) or relative.startswith("/") or "\\" in relative
                or ".." in Path(relative).parts or relative in (".", "")):
            raise RulesetError("ruleset manifest has an unsafe path")
        target = path / relative
        if not target.resolve().is_relative_to(path.resolve()):
            raise RulesetError("ruleset manifest path leaves the bundle")
        if not target.is_file():
            raise RulesetError(f"ruleset manifest file missing: {relative}")
        actual = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual != digest:
            raise RulesetError(f"ruleset file hash mismatch: {relative}")
    if allow_unsigned and not manifest.get("signature"):
        return {"verified": False, "dev_mode": True, "signing_key": None,
                "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest()}
    signature = manifest.get("signature")
    key_id = manifest.get("key_id")
    if not isinstance(signature, str) or not isinstance(key_id, str):
        raise RulesetError("ruleset manifest signature or key_id missing")
    keys = _trusted_keys()
    public_b64 = keys.get(key_id)
    if not public_b64:
        raise RulesetError(f"untrusted ruleset signing key: {key_id}")
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as exc:
        raise RulesetError("cryptography is required to verify ruleset manifests") from exc
    try:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_b64))
        key.verify(base64.b64decode(signature), _canonical_manifest_payload(manifest))
    except (InvalidSignature, ValueError) as exc:
        raise RulesetError("ruleset manifest signature is invalid") from exc
    return {"verified": True, "dev_mode": False, "signing_key": key_id,
            "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest()}


def _probe_scorer_version(scorer_path: Path, bar: int) -> str:
    sample = (
        "This is a short sample of plain prose with enough words to be scored. "
        "The operator reads the report and checks the result before the meeting. " * 8
    )
    fh = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8")
    try:
        fh.write(sample)
        fh.close()
        proc = subprocess.run(
            [sys.executable, str(scorer_path), "--file", fh.name, "--json", "--bar", str(bar)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0:
            raise RulesetError("ruleset scorer version probe failed")
        data = json.loads(proc.stdout)
        return str(data["files"][0]["version"])
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
        raise RulesetError(f"ruleset scorer version probe failed: {exc}") from exc
    finally:
        try:
            os.unlink(fh.name)
        except OSError:
            pass


def ruleset_path(override: str | None = None) -> Path:
    raw = (override if override is not None else os.environ.get("RULESET_PATH", "")).strip()
    if not raw:
        return _BUNDLES_DIR / DEFAULT_BUNDLE
    candidate = Path(raw).expanduser()
    if not candidate.exists() and "/" not in raw and "\\" not in raw:
        shipped = _BUNDLES_DIR / raw
        if shipped.is_dir():
            return shipped.resolve()
    return candidate.resolve()


@lru_cache(maxsize=32)
def _load(path_str: str, bar_env: str, unsigned_env: str) -> Ruleset:
    return Ruleset(Path(path_str), allow_unsigned=unsigned_env == "1")


def clear_cache() -> None:
    _load.cache_clear()


def current(override: str | None = None) -> Ruleset:
    """Load the active bundle (request override, RULESET_PATH, or shipped FAA)."""
    path = ruleset_path(override)
    try:
        return _load(str(path), os.environ.get("BAR", ""), os.environ.get("ALLOW_UNSIGNED_BUNDLES", ""))
    except RulesetError:
        raise
    except OSError as exc:
        raise RulesetError(f"ruleset unavailable: {exc}") from exc


def list_bundles() -> list[dict[str, Any]]:
    """List every valid shipped bundle plus a configured custom bundle."""
    found: dict[str, Ruleset] = {}
    for directory in sorted(_BUNDLES_DIR.iterdir()):
        if not directory.is_dir() or not (directory / "ruleset.json").is_file():
            continue
        try:
            rs = Ruleset(directory)
            found[rs.id] = rs
        except RulesetError:
            continue
    override = os.environ.get("RULESET_PATH", "").strip()
    if override:
        try:
            rs = current(override)
            found[rs.id] = rs
        except RulesetError:
            pass
    return [found[key].as_dict() for key in sorted(found)]


def get_ruleset(bundle_id: str) -> Ruleset:
    override = os.environ.get("RULESET_PATH", "").strip()
    if override:
        active = current(override)
        if active.id == bundle_id:
            return active
    path = _BUNDLES_DIR / bundle_id
    if bundle_id in ("..", ".", "") or "/" in bundle_id or "\\" in bundle_id or not path.is_dir():
        raise RulesetError(f"unknown ruleset: {bundle_id}")
    return current(bundle_id)
