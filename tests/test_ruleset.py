"""Ruleset validation, registry, overrides, and integrity checks."""

import json
import shutil
from pathlib import Path

import pytest

from plain_language_desk.ruleset import (
    Ruleset, RulesetError, clear_cache, current, get_ruleset, list_bundles, ruleset_path,
)

ROOT = Path(__file__).resolve().parents[1]
BUNDLES = ROOT / "src" / "plain_language_desk" / "rulesets"
BUNDLE = BUNDLES / "faa-plain-language"


def _copy_bundle(tmp_path: Path, name: str = "custom") -> Path:
    target = tmp_path / name
    shutil.copytree(BUNDLE, target)
    return target


def test_default_bundle_loads_with_expected_identity():
    rs = current()
    assert rs.id == "faa-plain-language"
    assert rs.version == "1.0.0"
    assert rs.ref == "faa-plain-language@1.0.0"
    assert rs.bar == 80
    assert rs.scorer == "WPS/1.4"
    assert rs.language == "en"
    assert rs.exempt_below_words == 50
    assert rs.modes == ("minimal", "full")
    assert rs.integrity["verified"] is True
    assert rs.catalog


def test_bundle_carries_standard_scope_goldens_and_manifest():
    text = (BUNDLE / "RULESET.md").read_text().lower()
    assert "faa order 1000.36a" in text and "ws-04" in text
    assert (BUNDLE / "manifest.json").exists()
    assert current().conformance_scope["limits"]
    for name in ("clean.md", "mid.md", "bad.md"):
        assert (BUNDLE / "golden" / name).exists()


def test_all_shipped_bundles_are_listed_and_verified():
    bundles = list_bundles()
    by_id = {item["id"]: item for item in bundles}
    assert set(by_id) == {"faa-plain-language", "iso-24495", "asd-ste100", "din-8581"}
    assert all(item["integrity"]["verified"] for item in by_id.values())
    assert by_id["din-8581"]["language"] == "de"


def test_bar_env_overrides_and_invalid_bar_fails(monkeypatch):
    monkeypatch.setenv("BAR", "90")
    assert Ruleset(BUNDLE).bar == 90
    monkeypatch.setenv("BAR", "200")
    with pytest.raises(RulesetError):
        Ruleset(BUNDLE)
    monkeypatch.setenv("BAR", "abc")
    with pytest.raises(RulesetError):
        Ruleset(BUNDLE)


def test_ruleset_path_env_points_at_another_unsigned_dev_bundle(monkeypatch, tmp_path):
    alt = _copy_bundle(tmp_path, "work-plain-language")
    (alt / "manifest.json").unlink()
    cfg = json.loads((alt / "ruleset.json").read_text())
    cfg["id"] = "work-plain-language"
    cfg["version"] = "0.1.0"
    (alt / "ruleset.json").write_text(json.dumps(cfg))
    monkeypatch.setenv("RULESET_PATH", str(alt))
    monkeypatch.setenv("ALLOW_UNSIGNED_BUNDLES", "1")
    clear_cache()
    rs = current()
    assert rs.id == "work-plain-language"
    assert rs.ref == "work-plain-language@0.1.0"
    assert rs.integrity["verified"] is False and rs.integrity["dev_mode"] is True


def test_unsigned_bundle_is_rejected_without_dev_flag(tmp_path):
    alt = _copy_bundle(tmp_path, "unsigned")
    (alt / "manifest.json").unlink()
    with pytest.raises(RulesetError):
        Ruleset(alt)


def test_tampered_bundle_is_rejected_even_in_dev_mode(tmp_path):
    alt = _copy_bundle(tmp_path, "tampered")
    prompt = alt / "rewrite-prompt-full.txt"
    prompt.write_text(prompt.read_text() + " tamper")
    with pytest.raises(RulesetError, match="hash mismatch"):
        Ruleset(alt, allow_unsigned=True)


def test_missing_bundle_fails_loudly(monkeypatch, tmp_path):
    monkeypatch.setenv("RULESET_PATH", str(tmp_path / "nope"))
    clear_cache()
    with pytest.raises(RulesetError):
        current()


def test_unknown_ruleset_raises():
    with pytest.raises(RulesetError):
        get_ruleset("not-a-bundle")


@pytest.mark.parametrize("field,value", [
    ("bar", 200), ("bar", "80"), ("exempt_below_words", -1),
    ("language", "fr"), ("modes", ["minimal"]), ("version", "1.0"),
])
def test_invalid_bundle_config_is_rejected(tmp_path, field, value):
    alt = _copy_bundle(tmp_path, "badcfg")
    cfg = json.loads((alt / "ruleset.json").read_text())
    cfg[field] = value
    (alt / "ruleset.json").write_text(json.dumps(cfg))
    with pytest.raises(RulesetError):
        Ruleset(alt, allow_unsigned=True)


def test_scorer_version_mismatch_is_rejected(tmp_path):
    alt = _copy_bundle(tmp_path, "badversion")
    (alt / "manifest.json").unlink()
    (alt / "scorer.py").write_text(
        "import argparse, json, sys\n"
        "ap=argparse.ArgumentParser(); ap.add_argument('--file'); ap.add_argument('--json', action='store_true'); ap.add_argument('--bar', type=int, default=80)\n"
        "a=ap.parse_args()\n"
        "print(json.dumps({'files':[{'file':a.file,'score':100,'version':'WRONG/9.9','doc_words':60,'avg_sentence_words':10,'findings':[]}]}))\n"
    )
    with pytest.raises(RulesetError, match="version mismatch"):
        Ruleset(alt, allow_unsigned=True)


def test_bare_ruleset_name_resolves_to_shipped_bundle(monkeypatch):
    monkeypatch.setenv("RULESET_PATH", "din-8581")
    assert ruleset_path() == BUNDLES / "din-8581"
    assert current().ref == "din-8581@1.0.0"
