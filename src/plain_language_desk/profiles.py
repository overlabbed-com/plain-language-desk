"""Versioned domain profiles: validated data, integrity manifest, and registry."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

DEFAULT_PROFILE = "general"
DEFAULT_PASSIVE_RATIO_THRESHOLDS = (0.10, 0.25)
_DEFAULT_DIR = Path(__file__).resolve().parents[2] / "profiles"

SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
PROFILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
PRESET_ID_RE = re.compile(r"^[a-z0-9_]{1,64}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

REQUIRED_FIELDS = (
    "id", "version", "base_ruleset", "audience_presets", "approved_terms",
    "acronym_allowlist", "genre_checklist", "prompt_guidance", "scoring_overrides",
)
ALLOWED_FIELDS = frozenset(REQUIRED_FIELDS) | frozenset(("schema", "description", "prompt_version"))
REQUIRED_PRESETS = (
    "general", "security_executive", "incident_responder",
    "technical_operator", "policy_reader",
)
ALLOWED_PRESET_KEYS = frozenset(("version", "text", "label"))
ALLOWED_OVERRIDE_KEYS = frozenset(("reason", "domain_identifiers", "passive_ratio_thresholds"))
ALLOWED_MANIFEST_ENTRY_KEYS = frozenset(("file", "version", "sha256"))


class ProfileError(RuntimeError):
    """A profile could not be loaded, validated, or selected.

    Codes: profile_not_found, profile_version_mismatch, profile_invalid,
    profile_integrity_error, profile_unavailable, audience_preset_not_found.
    """

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def _invalid(message: str, details: dict[str, Any] | None = None) -> ProfileError:
    return ProfileError("profile_invalid", message, details)


def _integrity(message: str) -> ProfileError:
    return ProfileError("profile_integrity_error", message)


def _bounded_text(value: Any, field: str, *, max_length: int, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise _invalid(f"{field} must be a string")
    if "\x00" in value:
        raise _invalid(f"{field} contains a NUL byte")
    if not allow_empty and not value.strip():
        raise _invalid(f"{field} must not be empty")
    if len(value) > max_length:
        raise _invalid(f"{field} must be at most {max_length} characters")
    return value


def _term_list(value: Any, field: str, *, max_items: int = 500, max_length: int = 200) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise _invalid(f"{field} must be a list of strings")
    if len(value) > max_items:
        raise _invalid(f"{field} must have at most {max_items} entries")
    items: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise _invalid(f"{field} must contain non-empty strings")
        if len(item) > max_length:
            raise _invalid(f"{field} entries must be at most {max_length} characters")
        if any(char in item for char in ("\n", "\r", "\x00")):
            raise _invalid(f"{field} entries must be single-line data, not instructions")
        if item in seen:
            raise _invalid(f"{field} contains duplicate entry {item!r}")
        seen.add(item)
        items.append(item)
    return tuple(items)


def _validate_presets(raw: Any, *, profile_id: str) -> dict[str, dict[str, str]]:
    if not isinstance(raw, dict) or not raw:
        raise _invalid(f"profile {profile_id}: audience_presets must be a non-empty object")
    missing = [name for name in REQUIRED_PRESETS if name not in raw]
    if missing:
        raise _invalid(f"profile {profile_id}: audience_presets missing required presets: {', '.join(missing)}")
    if len(raw) > 50:
        raise _invalid(f"profile {profile_id}: audience_presets must have at most 50 entries")
    presets: dict[str, dict[str, str]] = {}
    for name, preset in raw.items():
        if not isinstance(name, str) or not PRESET_ID_RE.match(name):
            raise _invalid(f"profile {profile_id}: invalid audience preset name {name!r}")
        if not isinstance(preset, dict):
            raise _invalid(f"profile {profile_id}: audience preset {name!r} must be an object")
        unknown = sorted(set(preset) - ALLOWED_PRESET_KEYS)
        if unknown:
            raise _invalid(
                f"profile {profile_id}: audience preset {name!r} has unsupported fields: {', '.join(unknown)}"
            )
        version = preset.get("version")
        if not isinstance(version, str) or not SEMVER_RE.match(version):
            raise _invalid(f"profile {profile_id}: audience preset {name!r} needs a semantic version")
        text = _bounded_text(preset.get("text"), f"audience_presets.{name}.text", max_length=2000)
        label = _bounded_text(
            preset.get("label", name), f"audience_presets.{name}.label", max_length=100
        )
        presets[name] = {"version": version, "label": label, "text": text}
    return presets


def _validate_overrides(raw: Any, *, profile_id: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise _invalid(f"profile {profile_id}: scoring_overrides must be an object")
    unknown = sorted(set(raw) - ALLOWED_OVERRIDE_KEYS)
    if unknown:
        raise _invalid(
            f"profile {profile_id}: unsafe or unsupported scoring override(s): {', '.join(unknown)}",
            {"fields": unknown},
        )
    reason = _bounded_text(
        raw.get("reason"), f"profile {profile_id}: scoring_overrides.reason", max_length=1000
    )
    overrides: dict[str, Any] = {"reason": reason}
    if "domain_identifiers" in raw:
        value = raw["domain_identifiers"]
        if not isinstance(value, bool):
            raise _invalid(f"profile {profile_id}: scoring_overrides.domain_identifiers must be a boolean")
        overrides["domain_identifiers"] = value
    if "passive_ratio_thresholds" in raw:
        value = raw["passive_ratio_thresholds"]
        if (not isinstance(value, (list, tuple)) or len(value) != 2
                or any(isinstance(item, bool) or not isinstance(item, (int, float)) for item in value)):
            raise _invalid(f"profile {profile_id}: passive_ratio_thresholds must be two numbers")
        lower, upper = float(value[0]), float(value[1])
        if not 0.0 <= lower < upper <= 1.0:
            raise _invalid(
                f"profile {profile_id}: passive_ratio_thresholds must satisfy 0 <= lower < upper <= 1"
            )
        overrides["passive_ratio_thresholds"] = [lower, upper]
    return overrides


def _validate_profile(raw: Any, *, expected_id: str, expected_version: str | None = None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise _invalid(f"profile {expected_id}: profile file must be a JSON object")
    missing = [field for field in REQUIRED_FIELDS if field not in raw]
    if missing:
        raise _invalid(f"profile {expected_id}: missing required fields: {', '.join(missing)}")
    unknown = sorted(set(raw) - ALLOWED_FIELDS)
    if unknown:
        raise _invalid(f"profile {expected_id}: unsupported fields: {', '.join(unknown)}")
    if "schema" in raw and (isinstance(raw["schema"], bool) or raw["schema"] != 1):
        raise _invalid(f"profile {expected_id}: schema must be 1")
    profile_id = raw["id"]
    if not isinstance(profile_id, str) or not PROFILE_ID_RE.match(profile_id):
        raise _invalid(f"profile {expected_id}: id is invalid")
    if profile_id != expected_id:
        raise _integrity(
            f"profile file id {profile_id!r} does not match manifest entry {expected_id!r}"
        )
    version = raw["version"]
    if not isinstance(version, str) or not SEMVER_RE.match(version):
        raise _invalid(f"profile {profile_id}: version must be semantic x.y.z")
    if expected_version is not None and version != expected_version:
        raise _integrity(
            f"profile {profile_id}: file version {version} does not match manifest version {expected_version}"
        )
    base_ruleset = _bounded_text(
        raw["base_ruleset"], f"profile {profile_id}: base_ruleset", max_length=100
    )
    if not PROFILE_ID_RE.match(base_ruleset):
        raise _invalid(f"profile {profile_id}: base_ruleset is invalid")
    description = ""
    if "description" in raw:
        description = _bounded_text(
            raw["description"], f"profile {profile_id}: description", max_length=1000, allow_empty=True
        )
    prompt_version = raw.get("prompt_version", version)
    if not isinstance(prompt_version, str) or not SEMVER_RE.match(prompt_version):
        raise _invalid(f"profile {profile_id}: prompt_version must be semantic x.y.z")
    prompt_guidance = _bounded_text(
        raw["prompt_guidance"], f"profile {profile_id}: prompt_guidance", max_length=8000
    )
    presets = _validate_presets(raw["audience_presets"], profile_id=profile_id)
    approved_terms = _term_list(raw["approved_terms"], f"profile {profile_id}: approved_terms")
    acronym_allowlist = _term_list(raw["acronym_allowlist"], f"profile {profile_id}: acronym_allowlist")
    checklist = _term_list(
        raw["genre_checklist"], f"profile {profile_id}: genre_checklist", max_items=100, max_length=500
    )
    if not checklist:
        raise _invalid(f"profile {profile_id}: genre_checklist must not be empty")
    overrides = _validate_overrides(raw["scoring_overrides"], profile_id=profile_id)
    return {
        "id": profile_id,
        "version": version,
        "base_ruleset": base_ruleset,
        "description": description,
        "prompt_version": prompt_version,
        "prompt_guidance": prompt_guidance,
        "audience_presets": presets,
        "approved_terms": approved_terms,
        "acronym_allowlist": acronym_allowlist,
        "genre_checklist": checklist,
        "scoring_overrides": overrides,
    }


class Profile:
    """One validated domain profile plus its integrity metadata."""

    def __init__(self, data: dict[str, Any], *, path: Path, hash_pin: str, integrity: dict[str, Any]):
        self.path = Path(path)
        self.id: str = data["id"]
        self.version: str = data["version"]
        self.base_ruleset: str = data["base_ruleset"]
        self.description: str = data["description"]
        self.prompt_version: str = data["prompt_version"]
        self.prompt_guidance: str = data["prompt_guidance"]
        self.audience_presets: dict[str, dict[str, str]] = {
            name: dict(preset) for name, preset in data["audience_presets"].items()
        }
        self.approved_terms: tuple[str, ...] = tuple(data["approved_terms"])
        self.acronym_allowlist: tuple[str, ...] = tuple(data["acronym_allowlist"])
        self.genre_checklist: tuple[str, ...] = tuple(data["genre_checklist"])
        self.scoring_overrides: dict[str, Any] = {
            key: (list(value) if isinstance(value, list) else value)
            for key, value in data["scoring_overrides"].items()
        }
        self.hash_pin: str = hash_pin
        self.integrity: dict[str, Any] = dict(integrity)

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"

    @property
    def digest(self) -> str:
        return self.hash_pin

    @property
    def domain_identifiers(self) -> bool:
        return bool(self.scoring_overrides.get("domain_identifiers", False))

    @property
    def passive_ratio_thresholds(self) -> tuple[float, float] | None:
        value = self.scoring_overrides.get("passive_ratio_thresholds")
        return (float(value[0]), float(value[1])) if value is not None else None

    @property
    def acronym_whitelist(self) -> frozenset[str]:
        return frozenset(self.acronym_allowlist)

    def audience_preset(self, preset_id: str | None) -> dict[str, Any] | None:
        """Return a versioned preset with its id, or None when no preset is selected."""
        if preset_id is None:
            return None
        preset = self.audience_presets.get(preset_id)
        if preset is None:
            raise ProfileError(
                "audience_preset_not_found",
                f"unknown audience preset {preset_id!r} for profile {self.ref}",
                {
                    "profile": self.ref,
                    "audience_preset": preset_id,
                    "available": sorted(self.audience_presets),
                },
            )
        return {"id": preset_id, **preset}

    def overrides(self) -> list[dict[str, Any]]:
        """Return every explicit override record with its reason."""
        reason = self.scoring_overrides["reason"]
        records: list[dict[str, Any]] = []
        if self.approved_terms:
            records.append({"key": "approved_terms", "value": list(self.approved_terms), "reason": reason})
        if self.acronym_allowlist:
            records.append({"key": "acronym_allowlist", "value": list(self.acronym_allowlist), "reason": reason})
        for key in ("domain_identifiers", "passive_ratio_thresholds"):
            if key in self.scoring_overrides:
                value = self.scoring_overrides[key]
                records.append({
                    "key": key,
                    "value": list(value) if isinstance(value, list) else value,
                    "reason": reason,
                })
        return records

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "version": self.version,
            "ref": self.ref,
            "base_ruleset": self.base_ruleset,
            "description": self.description,
            "prompt_version": self.prompt_version,
            "prompt_guidance": self.prompt_guidance,
            "audience_presets": {name: dict(preset) for name, preset in self.audience_presets.items()},
            "approved_terms": list(self.approved_terms),
            "acronym_allowlist": list(self.acronym_allowlist),
            "genre_checklist": list(self.genre_checklist),
            "scoring_overrides": {
                key: (list(value) if isinstance(value, list) else value)
                for key, value in self.scoring_overrides.items()
            },
            "overrides": self.overrides(),
            "hash_pin": self.hash_pin,
            "digest": self.digest,
            "integrity": dict(self.integrity),
        }

    def as_metadata(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "version": self.version,
            "ref": self.ref,
            "base_ruleset": self.base_ruleset,
            "description": self.description,
            "prompt_version": self.prompt_version,
            "audience_presets": {
                name: {"version": preset["version"], "label": preset["label"]}
                for name, preset in self.audience_presets.items()
            },
            "hash_pin": self.hash_pin,
            "digest": self.digest,
            "integrity": dict(self.integrity),
        }


def profiles_dir() -> Path:
    """Return the active profiles directory (PROFILES_DIR override or shipped data)."""
    override = os.environ.get("PROFILES_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return _DEFAULT_DIR.resolve()


def _is_shipped(base: Path) -> bool:
    return base.resolve() == _DEFAULT_DIR.resolve()


def _read_manifest(path: Path) -> tuple[dict[str, Any], str]:
    try:
        raw_bytes = path.read_bytes()
        manifest = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _integrity(f"invalid profiles manifest: {exc}") from exc
    manifest_sha = hashlib.sha256(raw_bytes).hexdigest()
    if not isinstance(manifest, dict):
        raise _integrity("profiles manifest must be a JSON object")
    if "schema" in manifest and (isinstance(manifest["schema"], bool) or manifest["schema"] != 1):
        raise _integrity("profiles manifest schema must be 1")
    entries = manifest.get("profiles")
    if not isinstance(entries, dict) or not entries:
        raise _integrity("profiles manifest must contain a non-empty profiles object")
    seen_files: set[str] = set()
    for name, entry in entries.items():
        if not isinstance(name, str) or not PROFILE_ID_RE.match(name):
            raise _integrity(f"profiles manifest has invalid profile id {name!r}")
        if not isinstance(entry, dict):
            raise _integrity(f"profiles manifest entry {name!r} must be an object")
        unknown = sorted(set(entry) - ALLOWED_MANIFEST_ENTRY_KEYS)
        if unknown:
            raise _integrity(f"profiles manifest entry {name!r} has unsupported fields: {', '.join(unknown)}")
        file_name = entry.get("file")
        version = entry.get("version")
        digest = entry.get("sha256")
        if (not isinstance(file_name, str) or not file_name.endswith(".json")
                or file_name == "manifest.json" or Path(file_name).name != file_name
                or file_name.startswith(".") or "/" in file_name or "\\" in file_name):
            raise _integrity(f"profiles manifest entry {name!r} has an unsafe file name")
        if file_name in seen_files:
            raise _integrity(f"profiles manifest pins the same file twice: {file_name}")
        seen_files.add(file_name)
        if not isinstance(version, str) or not SEMVER_RE.match(version):
            raise _integrity(f"profiles manifest entry {name!r} has an invalid version")
        if not isinstance(digest, str) or not SHA256_RE.match(digest):
            raise _integrity(f"profiles manifest entry {name!r} has an invalid sha256")
    return manifest, manifest_sha


def _load_manifest_profiles(base: Path, manifest: dict[str, Any], manifest_sha: str) -> dict[str, Profile]:
    integrity = {"verified": True, "dev_mode": False, "manifest_sha256": manifest_sha}
    profiles: dict[str, Profile] = {}
    listed: set[Path] = set()
    resolved_base = base.resolve()
    for name, entry in manifest["profiles"].items():
        target = base / entry["file"]
        try:
            in_base = target.resolve().is_relative_to(resolved_base)
        except OSError:
            in_base = False
        if not in_base:
            raise _integrity(f"profiles manifest path leaves the profile directory: {entry['file']}")
        listed.add(target.resolve())
        if not target.is_file():
            raise _integrity(f"profiles manifest file missing: {entry['file']}")
        try:
            raw_bytes = target.read_bytes()
        except OSError as exc:
            raise _integrity(f"profile file unreadable: {entry['file']}: {exc}") from exc
        actual = hashlib.sha256(raw_bytes).hexdigest()
        if actual != entry["sha256"]:
            raise _integrity(f"profile file hash mismatch: {entry['file']}")
        try:
            raw = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise _invalid(f"invalid profile JSON in {entry['file']}: {exc}") from exc
        data = _validate_profile(raw, expected_id=name, expected_version=entry["version"])
        profiles[name] = Profile(data, path=target, hash_pin=actual, integrity=dict(integrity))
    for candidate in sorted(base.glob("*.json")):
        if candidate.name == "manifest.json":
            continue
        if candidate.resolve() not in listed:
            raise _integrity(f"profile file not pinned by manifest: {candidate.name}")
    if not profiles:
        raise _integrity("profiles manifest lists no profiles")
    return profiles


def _load_unsigned_profiles(base: Path) -> dict[str, Profile]:
    integrity = {"verified": False, "dev_mode": True, "manifest_sha256": None}
    profiles: dict[str, Profile] = {}
    for target in sorted(base.glob("*.json")):
        if target.name == "manifest.json" or not target.is_file():
            continue
        name = target.stem
        if not PROFILE_ID_RE.match(name):
            raise _invalid(f"profile file has invalid name: {target.name}")
        try:
            raw_bytes = target.read_bytes()
            raw = json.loads(raw_bytes.decode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise _invalid(f"invalid profile JSON in {target.name}: {exc}") from exc
        data = _validate_profile(raw, expected_id=name)
        profiles[name] = Profile(
            data, path=target, hash_pin=hashlib.sha256(raw_bytes).hexdigest(), integrity=dict(integrity)
        )
    if not profiles:
        raise ProfileError("profile_unavailable", f"no profiles found in {base}")
    return profiles


def _load_all(
    *, base_dir: Path | str | None = None, allow_unsigned: bool | None = None
) -> dict[str, Profile]:
    base = Path(base_dir).expanduser().resolve() if base_dir is not None else profiles_dir()
    if not base.is_dir():
        raise ProfileError("profile_unavailable", f"profiles directory is missing: {base}")
    if allow_unsigned is None:
        allow_unsigned = os.environ.get("ALLOW_UNSIGNED_BUNDLES", "") == "1"
    allow_unsigned = bool(allow_unsigned) and not _is_shipped(base)
    manifest_path = base / "manifest.json"
    if manifest_path.exists():
        try:
            manifest, manifest_sha = _read_manifest(manifest_path)
        except ProfileError:
            if not allow_unsigned:
                raise
        else:
            return _load_manifest_profiles(base, manifest, manifest_sha)
    if not allow_unsigned:
        raise _integrity(
            "profiles manifest is missing or invalid; pin profiles or set "
            "ALLOW_UNSIGNED_BUNDLES=1 for development"
        )
    return _load_unsigned_profiles(base)


def _parse_ref(name_or_ref: str) -> tuple[str, str | None]:
    if not isinstance(name_or_ref, str):
        raise ProfileError("profile_not_found", "profile reference must be a string")
    raw = name_or_ref.strip()
    if not raw:
        raise ProfileError("profile_not_found", "profile reference must not be empty")
    if raw.count("@") > 1:
        raise ProfileError("profile_invalid", f"invalid profile reference: {name_or_ref!r}")
    if "@" in raw:
        name, version = raw.split("@", 1)
        if not version:
            raise ProfileError("profile_invalid", f"invalid profile reference: {name_or_ref!r}")
    else:
        name, version = raw, None
    if not PROFILE_ID_RE.match(name):
        raise ProfileError("profile_not_found", f"unknown profile: {name_or_ref}")
    return name, version


def get_profile(name_or_ref: str = DEFAULT_PROFILE) -> Profile:
    """Load one verified profile by id or by pinned reference (id@version)."""
    name, version = _parse_ref(name_or_ref)
    profiles = _load_all()
    profile = profiles.get(name)
    if profile is None:
        raise ProfileError(
            "profile_not_found",
            f"unknown profile: {name_or_ref}",
            {"profile": name, "requested_version": version, "available": sorted(profiles)},
        )
    if version is not None and version != profile.version:
        raise ProfileError(
            "profile_version_mismatch",
            f"profile {name!r} version {version!r} is not available; "
            f"available version is {profile.version}",
            {
                "profile": name,
                "requested_version": version,
                "available_version": profile.version,
                "available_ref": profile.ref,
            },
        )
    return profile


def list_profiles() -> list[dict[str, Any]]:
    """Return metadata for every verified shipped profile."""
    return [profile.as_metadata() for _, profile in sorted(_load_all().items())]


def get_profile_detail(name_or_ref: str = DEFAULT_PROFILE) -> dict[str, Any]:
    return get_profile(name_or_ref).as_dict()


def get_profile_version(name_or_ref: str = DEFAULT_PROFILE) -> str:
    return get_profile(name_or_ref).version


def get_profile_ref(name_or_ref: str = DEFAULT_PROFILE) -> str:
    return get_profile(name_or_ref).ref


def get_profile_digest(name_or_ref: str = DEFAULT_PROFILE) -> str:
    return get_profile(name_or_ref).hash_pin


def hash_pin(name_or_ref: str = DEFAULT_PROFILE) -> str:
    return get_profile(name_or_ref).hash_pin


def profile_digest(name_or_ref: str = DEFAULT_PROFILE) -> str:
    return get_profile(name_or_ref).hash_pin


def get_audience_preset(name_or_ref: str, preset_id: str | None) -> dict[str, Any] | None:
    return get_profile(name_or_ref).audience_preset(preset_id)


def clear_cache() -> None:
    """Profiles are re-read from disk on each call; kept for registry symmetry."""
    return None
