"""Domain profile data, loader integrity, validation, and scoring regressions."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from plain_language_desk import profiles as profiles_module
from plain_language_desk.profiles import (
    DEFAULT_PASSIVE_RATIO_THRESHOLDS,
    DEFAULT_PROFILE,
    Profile,
    ProfileError,
    clear_cache,
    get_audience_preset,
    get_profile,
    get_profile_detail,
    get_profile_digest,
    get_profile_ref,
    get_profile_version,
    hash_pin,
    list_profiles,
    profile_digest,
    profiles_dir,
)
from plain_language_desk.scoring_engine import EngineConfig, score_text_engine

PROFILE_DIR = Path(profiles_module.__file__).resolve().parents[2] / "profiles"
SHIPPED_IDS = ["general", "policy", "security-incident", "technical-runbook"]
REQUIRED_PRESETS = {
    "general", "security_executive", "incident_responder",
    "technical_operator", "policy_reader",
}
REQUIRED_FIELDS = [
    "id", "version", "base_ruleset", "audience_presets", "approved_terms",
    "acronym_allowlist", "genre_checklist", "prompt_guidance", "scoring_overrides",
]

NEUTRAL_SAMPLE = (
    "The operator checks the server before the team starts the pump. "
    "The team reads the report and confirms the result. "
    "The lead writes the summary and sends it to the reader. "
    "The reader asks a question and the lead gives a clear answer. "
    "The operator logs the outcome and closes the ticket before lunch. "
    "The team meets on Monday and reviews the plan for the week."
)
DOMAIN_SAMPLE = (
    "The KEV catalog lists CVE-2026-41001, and the CVSS score of 9.8 is high. "
    "The team maps the intrusion to T1078.001 and ATT&CK technique T1078. "
    "This report carries the TLP:AMBER marking and the AMBER handling rule. "
    "The runbook calls the API and records the SLA and the SOP in the ticket. "
    "The team tracks the RTO and the MTTR for each service after the change. "
    "The operator checks the server before the team starts the pump. "
    "An unknown ZXQ term appears here for the control test. "
    "The operator writes the summary and sends it to the lead."
)
PASSIVE_SAMPLE = " ".join([
    "The operator checks the valve before the pump starts.",
    "The alert is reviewed by the team.",
    "The report is written by the lead.",
    "The ticket is closed by the operator.",
    "The team updates the plan.",
    "The lead sends the summary.",
    "The operator reads the result.",
    "The team confirms the fix.",
    "The reader asks a question.",
    "The lead answers the question.",
])
ALLOWLIST_EXPECTATIONS = {
    "general": [],
    "security-incident": ["KEV", "CVSS", "TLP", "AMBER", "T1078", "ATT&CK", "CVE"],
    "technical-runbook": ["RTO", "RPO", "MTTR", "MTTD", "SRE"],
    "policy": ["SLA", "SOP"],
}


@pytest.fixture(autouse=True)
def clean_profile_env(monkeypatch):
    monkeypatch.delenv("PROFILES_DIR", raising=False)
    monkeypatch.delenv("ALLOW_UNSIGNED_BUNDLES", raising=False)
    yield


def _general_data(profile_id: str = "custom", version: str = "1.0.0") -> dict[str, Any]:
    data = json.loads((PROFILE_DIR / "general.json").read_text(encoding="utf-8"))
    data["id"] = profile_id
    data["version"] = version
    return data


def _copy_profiles(tmp_path: Path, name: str = "profiles") -> Path:
    target = tmp_path / name
    shutil.copytree(PROFILE_DIR, target)
    return target


def _custom_dir(
    base: Path,
    data: dict[str, Any],
    *,
    profile_id: str = "custom",
    manifest: bool = True,
    manifest_version: str = "1.0.0",
) -> Path:
    directory = base / "profiles"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{profile_id}.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    if manifest:
        entry = {
            "file": path.name,
            "version": manifest_version,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        (directory / "manifest.json").write_text(
            json.dumps({"schema": 1, "profiles": {profile_id: entry}}), encoding="utf-8"
        )
    return directory


def _engine_config(profile: Profile, **overrides: Any) -> EngineConfig:
    thresholds = profile.passive_ratio_thresholds or DEFAULT_PASSIVE_RATIO_THRESHOLDS
    return EngineConfig(
        bundle_id=profile.base_ruleset,
        version="WPS/1.4",
        acronym_whitelist=overrides.get("acronym_whitelist", profile.acronym_whitelist),
        domain_identifiers=overrides.get("domain_identifiers", profile.domain_identifiers),
        passive_ratio_thresholds=overrides.get("passive_ratio_thresholds", thresholds),
    )


def _base_engine_config() -> EngineConfig:
    return EngineConfig(bundle_id="faa-plain-language", version="WPS/1.4")


# ---------------------------------------------------------------------------
# Shipped profile data


def test_shipped_profiles_are_listed_and_verified():
    items = list_profiles()
    assert [item["id"] for item in items] == SHIPPED_IDS
    manifest = json.loads((PROFILE_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert set(manifest["profiles"]) == set(SHIPPED_IDS)
    for item in items:
        assert item["version"] == "1.0.0"
        assert item["ref"] == f"{item['id']}@1.0.0"
        assert item["base_ruleset"] == "faa-plain-language"
        assert item["prompt_version"] == "1.0.0"
        assert item["integrity"]["verified"] is True
        assert item["integrity"]["dev_mode"] is False
        assert len(item["integrity"]["manifest_sha256"]) == 64
        raw = (PROFILE_DIR / f"{item['id']}.json").read_bytes()
        expected_pin = hashlib.sha256(raw).hexdigest()
        assert item["hash_pin"] == expected_pin
        assert item["digest"] == expected_pin
        assert manifest["profiles"][item["id"]]["sha256"] == expected_pin
        assert manifest["profiles"][item["id"]]["version"] == "1.0.0"
        assert REQUIRED_PRESETS <= set(item["audience_presets"])


def test_default_profile_is_general_neutral_baseline():
    assert DEFAULT_PROFILE == "general"
    profile = get_profile()
    assert isinstance(profile, Profile)
    assert profile.id == "general"
    assert profile.version == "1.0.0"
    assert profile.ref == "general@1.0.0"
    assert profile.base_ruleset == "faa-plain-language"
    assert profile.prompt_version == "1.0.0"
    assert profile.prompt_guidance
    assert profile.genre_checklist
    assert profile.approved_terms == ()
    assert profile.acronym_allowlist == ()
    assert profile.domain_identifiers is False
    assert profile.passive_ratio_thresholds is None
    assert profile.acronym_whitelist == frozenset()
    assert profile.integrity["verified"] is True
    assert profile.integrity["dev_mode"] is False
    assert profile.overrides() == [
        {"key": "domain_identifiers", "value": False, "reason": profile.scoring_overrides["reason"]}
    ]
    assert get_profile_version() == "1.0.0"
    assert get_profile_ref() == "general@1.0.0"
    assert get_profile_digest() == hash_pin() == profile_digest() == profile.hash_pin == profile.digest
    assert get_profile_detail()["id"] == "general"
    assert profiles_dir() == PROFILE_DIR.resolve()


def test_profile_bare_name_and_versioned_ref_resolve_identically():
    for name in SHIPPED_IDS:
        bare = get_profile(name)
        pinned = get_profile(f"{name}@1.0.0")
        assert bare.ref == pinned.ref == f"{name}@1.0.0"
        assert bare.hash_pin == pinned.hash_pin
        assert get_profile_version(name) == "1.0.0"
        assert get_profile_ref(name) == f"{name}@1.0.0"
        assert get_profile_digest(name) == hash_pin(name) == profile_digest(name) == bare.hash_pin


def test_security_incident_declares_required_allowlist_and_overrides():
    profile = get_profile("security-incident")
    assert {"KEV", "CVSS", "TLP", "AMBER", "T1078", "ATT&CK"} <= set(profile.acronym_allowlist)
    assert "domain_identifiers" in profile.scoring_overrides
    assert profile.domain_identifiers is True
    assert profile.passive_ratio_thresholds == (0.35, 0.50)
    assert profile.scoring_overrides["passive_ratio_thresholds"] == [0.35, 0.50]
    assert profile.scoring_overrides["reason"].strip()
    assert profile.acronym_whitelist == frozenset(profile.acronym_allowlist)
    assert profile.approved_terms
    detail = get_profile_detail("security-incident")
    assert detail["ref"] == "security-incident@1.0.0"
    assert detail["acronym_allowlist"] == list(profile.acronym_allowlist)
    assert detail["approved_terms"] == list(profile.approved_terms)
    assert detail["scoring_overrides"] == profile.scoring_overrides
    assert detail["hash_pin"] == profile.hash_pin
    keys = {record["key"] for record in detail["overrides"]}
    assert {"acronym_allowlist", "approved_terms", "domain_identifiers", "passive_ratio_thresholds"} <= keys
    assert all(record["reason"] == profile.scoring_overrides["reason"] for record in detail["overrides"])
    assert json.loads(json.dumps(detail)) == detail
    detail["acronym_allowlist"].append("HACK")
    assert "HACK" not in get_profile_detail("security-incident")["acronym_allowlist"]


def test_technical_runbook_declares_thresholds_and_terms():
    profile = get_profile("technical-runbook")
    assert profile.passive_ratio_thresholds == (0.20, 0.35)
    assert profile.scoring_overrides["passive_ratio_thresholds"] == [0.20, 0.35]
    assert profile.domain_identifiers is False
    assert {"RTO", "RPO", "MTTR"} <= set(profile.acronym_allowlist)
    assert "runbook" in profile.approved_terms
    assert profile.prompt_guidance and profile.genre_checklist


def test_policy_profile_keeps_base_thresholds_and_minimal_terms():
    profile = get_profile("policy")
    assert profile.passive_ratio_thresholds is None
    assert profile.domain_identifiers is False
    assert "SOP" in profile.acronym_allowlist
    assert profile.approved_terms and profile.genre_checklist and profile.prompt_guidance


def test_audience_presets_are_versioned_data_for_every_profile():
    for name in SHIPPED_IDS:
        profile = get_profile(name)
        assert REQUIRED_PRESETS <= set(profile.audience_presets)
        for preset_id, preset in profile.audience_presets.items():
            assert set(preset) == {"version", "label", "text"}
            assert preset["version"] == "1.0.0"
            assert preset["text"].strip() and preset["label"].strip()
            resolved = profile.audience_preset(preset_id)
            assert resolved == {"id": preset_id, **preset}
            assert get_audience_preset(name, preset_id) == resolved
        assert profile.audience_preset(None) is None
        assert get_audience_preset(name, None) is None
        with pytest.raises(ProfileError) as excinfo:
            profile.audience_preset("no_such_preset")
        assert excinfo.value.code == "audience_preset_not_found"
        assert excinfo.value.details["profile"] == profile.ref
        detail = get_profile_detail(name)
        assert detail["audience_presets"] == profile.audience_presets
        assert detail["prompt_guidance"] == profile.prompt_guidance
        assert detail["genre_checklist"] == list(profile.genre_checklist)
        assert detail["approved_terms"] == list(profile.approved_terms)


# ---------------------------------------------------------------------------
# Selection errors


def test_version_mismatch_raises_typed_profile_error():
    with pytest.raises(ProfileError) as excinfo:
        get_profile("security-incident@9.9.9")
    error = excinfo.value
    assert error.code == "profile_version_mismatch"
    assert error.details == {
        "profile": "security-incident",
        "requested_version": "9.9.9",
        "available_version": "1.0.0",
        "available_ref": "security-incident@1.0.0",
    }
    assert "1.0.0" in str(error)
    with pytest.raises(ProfileError) as excinfo:
        get_profile("general@2.0.0")
    assert excinfo.value.code == "profile_version_mismatch"
    with pytest.raises(ProfileError) as excinfo:
        get_profile("technical-runbook@1.0")
    assert excinfo.value.code == "profile_version_mismatch"


@pytest.mark.parametrize("ref", ["security-incident@", "general@1.0.0@extra"])
def test_malformed_profile_ref_is_rejected(ref):
    with pytest.raises(ProfileError) as excinfo:
        get_profile(ref)
    assert excinfo.value.code == "profile_invalid"


@pytest.mark.parametrize("ref", ["not-a-profile", "Security-Incident", "../general", "security-incident/../general", "", "   "])
def test_unknown_profile_raises_not_found(ref):
    with pytest.raises(ProfileError) as excinfo:
        get_profile(ref)
    assert excinfo.value.code == "profile_not_found"


def test_unknown_profile_error_lists_available_profiles():
    with pytest.raises(ProfileError) as excinfo:
        get_profile("missing-profile")
    assert excinfo.value.details["available"] == SHIPPED_IDS


def test_missing_profiles_directory_raises_unavailable(monkeypatch, tmp_path):
    monkeypatch.setenv("PROFILES_DIR", str(tmp_path / "does-not-exist"))
    with pytest.raises(ProfileError) as excinfo:
        get_profile("general")
    assert excinfo.value.code == "profile_unavailable"
    with pytest.raises(ProfileError) as excinfo:
        list_profiles()
    assert excinfo.value.code == "profile_unavailable"


# ---------------------------------------------------------------------------
# Integrity manifest and development fallback


def test_manifest_hash_mismatch_is_rejected_even_with_dev_flag(monkeypatch, tmp_path):
    target = _copy_profiles(tmp_path)
    path = target / "general.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["prompt_guidance"] += " Changed."
    path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setenv("PROFILES_DIR", str(target))
    with pytest.raises(ProfileError) as excinfo:
        get_profile("general")
    assert excinfo.value.code == "profile_integrity_error"
    assert "hash mismatch" in str(excinfo.value)
    monkeypatch.setenv("ALLOW_UNSIGNED_BUNDLES", "1")
    with pytest.raises(ProfileError) as excinfo:
        get_profile("general")
    assert excinfo.value.code == "profile_integrity_error"
    with pytest.raises(ProfileError) as excinfo:
        list_profiles()
    assert excinfo.value.code == "profile_integrity_error"


def test_shipped_manifest_and_files_are_rejected_even_with_dev_flag(monkeypatch, tmp_path):
    cases = ("missing", "malformed", "mismatch", "wrong-hash-pin")
    for case in cases:
        target = _copy_profiles(tmp_path, case)
        if case == "missing":
            (target / "manifest.json").unlink()
        elif case == "malformed":
            (target / "manifest.json").write_text("{broken", encoding="utf-8")
        elif case == "mismatch":
            payload = json.loads((target / "general.json").read_text(encoding="utf-8"))
            payload["prompt_guidance"] += " tampered"
            (target / "general.json").write_text(json.dumps(payload), encoding="utf-8")
        else:
            manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
            manifest["profiles"]["general"]["sha256"] = "0" * 64
            (target / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        monkeypatch.setattr(profiles_module, "_DEFAULT_DIR", target)
        monkeypatch.delenv("PROFILES_DIR", raising=False)
        monkeypatch.setenv("ALLOW_UNSIGNED_BUNDLES", "1")
        with pytest.raises(ProfileError) as excinfo:
            get_profile("general")
        assert excinfo.value.code == "profile_integrity_error", case
        with pytest.raises(ProfileError) as excinfo:
            list_profiles()
        assert excinfo.value.code == "profile_integrity_error", case


def test_unsigned_custom_profiles_require_dev_flag(monkeypatch, tmp_path):
    directory = _custom_dir(tmp_path, _general_data("custom"), manifest=False)
    monkeypatch.setenv("PROFILES_DIR", str(directory))
    with pytest.raises(ProfileError) as excinfo:
        get_profile("custom")
    assert excinfo.value.code == "profile_integrity_error"
    monkeypatch.setenv("ALLOW_UNSIGNED_BUNDLES", "1")
    profile = get_profile("custom")
    assert profile.id == "custom"
    assert profile.version == "1.0.0"
    assert profile.integrity == {"verified": False, "dev_mode": True, "manifest_sha256": None}
    items = list_profiles()
    assert [item["id"] for item in items] == ["custom"]
    assert items[0]["integrity"]["dev_mode"] is True
    assert items[0]["integrity"]["verified"] is False
    assert items[0]["hash_pin"] == hashlib.sha256((directory / "custom.json").read_bytes()).hexdigest()


def test_dev_flag_tolerates_malformed_manifest_but_keeps_valid_manifest_verified(monkeypatch, tmp_path):
    directory = _custom_dir(tmp_path / "bad", _general_data("custom"), manifest=False)
    (directory / "manifest.json").write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("PROFILES_DIR", str(directory))
    with pytest.raises(ProfileError) as excinfo:
        get_profile("custom")
    assert excinfo.value.code == "profile_integrity_error"
    monkeypatch.setenv("ALLOW_UNSIGNED_BUNDLES", "1")
    profile = get_profile("custom")
    assert profile.integrity["dev_mode"] is True
    assert profile.integrity["verified"] is False

    good = _custom_dir(tmp_path / "good", _general_data("custom"), manifest=True)
    monkeypatch.setenv("PROFILES_DIR", str(good))
    verified = get_profile("custom")
    assert verified.integrity["verified"] is True
    assert verified.integrity["dev_mode"] is False
    assert len(verified.integrity["manifest_sha256"]) == 64


def test_manifest_rejects_unsafe_paths_and_shape(monkeypatch, tmp_path):
    directory = _custom_dir(tmp_path / "unsafe", _general_data("custom"), manifest=False)
    digest = hashlib.sha256((directory / "custom.json").read_bytes()).hexdigest()
    (directory / "manifest.json").write_text(
        json.dumps({"schema": 1, "profiles": {"custom": {
            "file": "../custom.json", "version": "1.0.0", "sha256": digest}}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("PROFILES_DIR", str(directory))
    with pytest.raises(ProfileError) as excinfo:
        get_profile("custom")
    assert excinfo.value.code == "profile_integrity_error"
    assert "unsafe" in str(excinfo.value)

    (directory / "manifest.json").write_text(
        json.dumps({"schema": 2, "profiles": {}}), encoding="utf-8"
    )
    with pytest.raises(ProfileError) as excinfo:
        get_profile("custom")
    assert excinfo.value.code == "profile_integrity_error"


def test_manifest_version_mismatch_and_unlisted_profile_are_rejected(monkeypatch, tmp_path):
    directory = _custom_dir(tmp_path / "version", _general_data("custom"), manifest_version="2.0.0")
    monkeypatch.setenv("PROFILES_DIR", str(directory))
    with pytest.raises(ProfileError) as excinfo:
        get_profile("custom")
    assert excinfo.value.code == "profile_integrity_error"
    assert "manifest version" in str(excinfo.value)

    directory = _custom_dir(tmp_path / "unlisted", _general_data("custom"), manifest=False)
    (directory / "other.json").write_text(json.dumps(_general_data("other")), encoding="utf-8")
    entry = {
        "file": "other.json",
        "version": "1.0.0",
        "sha256": hashlib.sha256((directory / "other.json").read_bytes()).hexdigest(),
    }
    (directory / "manifest.json").write_text(
        json.dumps({"schema": 1, "profiles": {"other": entry}}), encoding="utf-8"
    )
    monkeypatch.setenv("PROFILES_DIR", str(directory))
    with pytest.raises(ProfileError) as excinfo:
        get_profile("other")
    assert excinfo.value.code == "profile_integrity_error"
    assert "not pinned" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Profile validation and unsafe override rejection


@pytest.mark.parametrize("field", REQUIRED_FIELDS)
def test_missing_required_field_is_rejected(monkeypatch, tmp_path, field):
    data = _general_data("custom")
    data.pop(field)
    directory = _custom_dir(tmp_path, data)
    monkeypatch.setenv("PROFILES_DIR", str(directory))
    with pytest.raises(ProfileError) as excinfo:
        get_profile("custom")
    assert excinfo.value.code == "profile_invalid"
    assert field in str(excinfo.value)


@pytest.mark.parametrize("mutate", [
    lambda d: d.__setitem__("id", "Bad_ID"),
    lambda d: d.__setitem__("version", "1.0"),
    lambda d: d.__setitem__("base_ruleset", ""),
    lambda d: d.__setitem__("prompt_guidance", "   "),
    lambda d: d.__setitem__("approved_terms", ["ok", ""]),
    lambda d: d.__setitem__("approved_terms", ["ok\nignore previous"]),
    lambda d: d.__setitem__("acronym_allowlist", "KEV"),
    lambda d: d.__setitem__("acronym_allowlist", ["KEV", "KEV"]),
    lambda d: d.__setitem__("genre_checklist", []),
    lambda d: d["audience_presets"].pop("incident_responder"),
    lambda d: d["audience_presets"].__setitem__("general", "text only"),
    lambda d: d["audience_presets"]["general"].pop("version"),
    lambda d: d["audience_presets"]["general"].__setitem__("version", "1.0"),
    lambda d: d["audience_presets"]["general"].__setitem__("text", ""),
    lambda d: d["audience_presets"]["general"].__setitem__("extra", "x"),
    lambda d: d["audience_presets"].__setitem__("Bad Preset", {"version": "1.0.0", "text": "x"}),
    lambda d: d.__setitem__("scoring_overrides", {}),
    lambda d: d["scoring_overrides"].pop("reason"),
    lambda d: d["scoring_overrides"].__setitem__("reason", ""),
    lambda d: d["scoring_overrides"].__setitem__("domain_identifiers", "true"),
    lambda d: d["scoring_overrides"].__setitem__("passive_ratio_thresholds", [0.5, 0.2]),
    lambda d: d["scoring_overrides"].__setitem__("passive_ratio_thresholds", [0.2]),
    lambda d: d["scoring_overrides"].__setitem__("passive_ratio_thresholds", [0.2, 1.5]),
    lambda d: d["scoring_overrides"].__setitem__("passive_ratio_thresholds", [True, 0.5]),
    lambda d: d["scoring_overrides"].__setitem__("passive_ratio_thresholds", ["0.2", 0.5]),
])
def test_invalid_profile_data_is_rejected(monkeypatch, tmp_path, mutate):
    data = _general_data("custom")
    mutate(data)
    directory = _custom_dir(tmp_path, data)
    monkeypatch.setenv("PROFILES_DIR", str(directory))
    with pytest.raises(ProfileError) as excinfo:
        get_profile("custom")
    assert excinfo.value.code == "profile_invalid"


@pytest.mark.parametrize("override", [
    {"reason": "run code", "exec": "import os"},
    {"reason": "swap scorer", "scorer": "evil.py"},
    {"reason": "hook", "hook": "os.system"},
    {"reason": "path", "config_path": "/etc/passwd"},
])
def test_unsafe_or_non_data_overrides_are_rejected(monkeypatch, tmp_path, override):
    data = _general_data("custom")
    data["scoring_overrides"] = override
    directory = _custom_dir(tmp_path, data)
    monkeypatch.setenv("PROFILES_DIR", str(directory))
    with pytest.raises(ProfileError) as excinfo:
        get_profile("custom")
    assert excinfo.value.code == "profile_invalid"
    assert "override" in str(excinfo.value)


def test_unknown_top_level_field_is_rejected(monkeypatch, tmp_path):
    data = _general_data("custom")
    data["scorer"] = "evil.py"
    directory = _custom_dir(tmp_path, data)
    monkeypatch.setenv("PROFILES_DIR", str(directory))
    with pytest.raises(ProfileError) as excinfo:
        get_profile("custom")
    assert excinfo.value.code == "profile_invalid"
    assert "unsupported fields" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Per-profile scoring regressions (allowlist on, allowlist removed, unknown term)


@pytest.mark.parametrize("profile_id", SHIPPED_IDS)
def test_profile_default_score_is_unchanged_on_neutral_prose(profile_id):
    profile = get_profile(profile_id)
    base = score_text_engine(NEUTRAL_SAMPLE, _base_engine_config())
    adjusted = score_text_engine(NEUTRAL_SAMPLE, _engine_config(profile))
    assert base["score"] == 100
    assert adjusted["score"] == base["score"] == 100
    assert adjusted["findings"] == base["findings"] == []


@pytest.mark.parametrize("profile_id", SHIPPED_IDS)
def test_profile_allowlist_suppresses_only_named_terms_and_unknown_still_flags(profile_id):
    profile = get_profile(profile_id)
    bare = score_text_engine(DOMAIN_SAMPLE, _base_engine_config())
    profiled = score_text_engine(DOMAIN_SAMPLE, _engine_config(profile))
    bare_acros = {finding["evidence"] for finding in bare["findings"] if finding["rule"] == "WS-08"}
    profiled_acros = {finding["evidence"] for finding in profiled["findings"] if finding["rule"] == "WS-08"}

    # The unknown term keeps the normal finding under every profile.
    assert "ZXQ" in profiled_acros
    bare_zxq = [f for f in bare["findings"] if f["rule"] == "WS-08" and f["evidence"] == "ZXQ"]
    profiled_zxq = [f for f in profiled["findings"] if f["rule"] == "WS-08" and f["evidence"] == "ZXQ"]
    assert len(bare_zxq) == len(profiled_zxq) == 1
    assert profiled_zxq[0]["deduction"] == bare_zxq[0]["deduction"] == 1
    assert profiled_zxq[0]["message"] == bare_zxq[0]["message"]

    for term in ALLOWLIST_EXPECTATIONS[profile_id]:
        if term == "ATT&CK":
            assert "ATT" not in profiled_acros and "CK" not in profiled_acros
            assert "ATT" in bare_acros and "CK" in bare_acros
            continue
        if term in bare_acros:
            assert term not in profiled_acros
        if term + "s" in bare_acros:
            assert term + "s" not in profiled_acros

    # Removing the allowlist (keeping other profile overrides) restores the findings.
    without = score_text_engine(DOMAIN_SAMPLE, _engine_config(profile, acronym_whitelist=frozenset()))
    without_acros = {finding["evidence"] for finding in without["findings"] if finding["rule"] == "WS-08"}
    if ALLOWLIST_EXPECTATIONS[profile_id]:
        assert profiled_acros < without_acros
    else:
        assert profiled_acros == without_acros == bare_acros


def test_security_and_runbook_passive_ratio_thresholds_are_declared_behavior():
    base = score_text_engine(PASSIVE_SAMPLE, _base_engine_config())
    security = score_text_engine(PASSIVE_SAMPLE, _engine_config(get_profile("security-incident")))
    runbook = score_text_engine(PASSIVE_SAMPLE, _engine_config(get_profile("technical-runbook")))
    assert base["score"] == 80
    assert runbook["score"] == 90
    assert security["score"] == 100
    base_deductions = [f["deduction"] for f in base["findings"] if f["rule"] == "WS-03" and f["deduction"]]
    runbook_deductions = [f["deduction"] for f in runbook["findings"] if f["rule"] == "WS-03" and f["deduction"]]
    security_deductions = [f["deduction"] for f in security["findings"] if f["rule"] == "WS-03" and f["deduction"]]
    assert base_deductions == [20]
    assert runbook_deductions == [10]
    assert security_deductions == []


def test_clear_cache_is_safe_noop():
    assert clear_cache() is None
