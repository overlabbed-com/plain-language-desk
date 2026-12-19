"""The shipped alternate ruleset bundles and their pinned goldens."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from plain_language_desk.ruleset import Ruleset, current
from plain_language_desk.scorer import score_text

ROOT = Path(__file__).resolve().parents[1]
BUNDLES = ROOT / "src" / "plain_language_desk" / "rulesets"
ALL_BUNDLES = [BUNDLES / name for name in ("faa-plain-language", "iso-24495", "asd-ste100", "din-8581")]
GOLDENS = {
    "faa-plain-language": {"clean.md": 95, "mid.md": 57, "bad.md": 29},
    "iso-24495": {"clean.md": 100, "mid.md": 76, "bad.md": 49},
    "asd-ste100": {"clean.md": 100, "mid.md": 86, "bad.md": 54},
    "din-8581": {"clean.md": 100, "mid.md": 91, "bad.md": 51},
}
SHALL_TEXT = "The operator shall review the report before the meeting starts."
_TAIL = " ".join(["The operator checks the valve before the team starts the pump."] * 5)
SEMICOLON_TEXT = "The check compares two digests; the values must match. " + _TAIL
GERMAN_PASSIVE_TEXT = "Es wird eine Prüfung durchgeführt."


@pytest.mark.parametrize("bundle", ALL_BUNDLES, ids=lambda p: p.name)
def test_bundle_has_scorer_config_and_catalog(bundle):
    rs = Ruleset(bundle)
    assert rs.version == "1.0.0"
    assert rs.bar == 80
    assert rs.scorer_path is not None and rs.scorer_path.exists()
    assert rs.catalog
    assert rs.conformance_scope["limits"]
    for name in ("clean.md", "mid.md", "bad.md"):
        assert (bundle / "golden" / name).exists()


@pytest.mark.parametrize("bundle", ALL_BUNDLES, ids=lambda p: p.name)
def test_bundle_scorer_is_deterministic_and_matches_goldens(bundle):
    expected = GOLDENS[bundle.name]
    for golden, score in expected.items():
        runs = []
        for _ in range(2):
            out = subprocess.run(
                [sys.executable, str(bundle / "scorer.py"), "--file", str(bundle / "golden" / golden), "--json"],
                capture_output=True, text=True, check=True,
            )
            report = json.loads(out.stdout)["files"][0]
            runs.append(report["score"])
            assert report["version"] == json.loads((bundle / "ruleset.json").read_text())["scorer"]
        assert runs == [score, score], f"{bundle.name}/{golden}"


@pytest.mark.asyncio
async def test_score_text_routes_to_the_bundle_scorer(monkeypatch):
    ste = BUNDLES / "asd-ste100"
    rs = Ruleset(ste)
    report = await score_text(SEMICOLON_TEXT, rs.scorer_path, bar=rs.bar)
    assert report["version"] == "STE/1.0"
    assert report["findings"]


@pytest.mark.asyncio
async def test_different_standards_score_differently():
    ste = Ruleset(BUNDLES / "asd-ste100")
    iso = Ruleset(BUNDLES / "iso-24495")
    ste_report = await score_text(SEMICOLON_TEXT, ste.scorer_path, bar=80)
    iso_report = await score_text(SEMICOLON_TEXT, iso.scorer_path, bar=80)
    assert ste_report["score"] < iso_report["score"]


@pytest.mark.asyncio
async def test_german_passive_only_din_flags():
    din = Ruleset(BUNDLES / "din-8581")
    iso = Ruleset(BUNDLES / "iso-24495")
    din_report = await score_text(GERMAN_PASSIVE_TEXT * 12, din.scorer_path, bar=80)
    iso_report = await score_text(GERMAN_PASSIVE_TEXT * 12, iso.scorer_path, bar=80)
    assert any(f["rule"] == "DIN-R4" for f in din_report["findings"])
    assert din_report["score"] < iso_report["score"]


def test_bare_ruleset_names_resolve(monkeypatch):
    from plain_language_desk.ruleset import clear_cache, ruleset_path
    for name in ("iso-24495", "asd-ste100", "din-8581"):
        monkeypatch.setenv("RULESET_PATH", name)
        clear_cache()
        assert ruleset_path().name == name
        assert current().id == name
