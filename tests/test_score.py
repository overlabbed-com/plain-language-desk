"""Scoring contract: bands, report shape, exemptions, spans, and languages."""

from pathlib import Path

import pytest

from plain_language_desk.scoring_engine import detect_language
from plain_language_desk.scorer import band, score_text

ROOT = Path(__file__).resolve().parents[1]
GOLDEN_DIR = ROOT / "src" / "plain_language_desk" / "rulesets" / "faa-plain-language" / "golden"
CLEAN = ("The operator checks the valve before the team starts the pump. " * 6).strip()


def test_band_mapping_is_relative_to_bar():
    assert band(95, 80) == "green"
    assert band(90, 80) == "green"
    assert band(85, 80) == "pass"
    assert band(80, 80) == "pass"
    assert band(79, 80) == "below_bar"
    assert band(95, 95) == "green"
    assert band(94, 95) == "below_bar"
    assert band(90, 95) == "below_bar"
    assert band(70, 95) == "below_bar"
    assert band(None, 80) == "exempt"


async def test_clean_and_bad_goldens():
    clean = await score_text((GOLDEN_DIR / "clean.md").read_text(), bar=80)
    assert clean["score"] == 95
    assert clean["band"] == "green"
    bad = await score_text((GOLDEN_DIR / "bad.md").read_text(), bar=80)
    assert bad["score"] == 29
    assert bad["band"] == "below_bar"
    assert len(bad["findings"]) >= 10


async def test_report_shape_has_no_temp_path():
    report = await score_text(CLEAN, bar=80)
    assert set(report) == {
        "version", "score", "band", "exempt", "exempt_reason", "words",
        "avg_sentence_words", "findings", "excluded_regions",
    }
    assert report["version"] == "WPS/1.4"
    assert "path" not in report


async def test_identical_calls_are_identical():
    first = await score_text(CLEAN, bar=80)
    second = await score_text(CLEAN, bar=80)
    assert first == second


async def test_markdown_segmentation_keeps_score_and_reports_exclusions():
    base_report = await score_text(CLEAN, bar=80)
    fenced = (
        "---\ntitle: x\ndraft: true\n---\n" + CLEAN +
        "\n\n```python\ndef very_very_long():\n    return 'it shall be noted and utilize the aforementioned'\n```\n"
        "\nInline `very very code` belongs to formatting.\n\n| a | very very table |\n|---|---|\n| 1 | 2 |\n"
    )
    fenced_report = await score_text(fenced, bar=80)
    assert fenced_report["score"] == base_report["score"]
    assert fenced_report["findings"] == base_report["findings"]
    kinds = {region["kind"] for region in fenced_report["excluded_regions"]}
    assert {"frontmatter", "fenced_code", "table", "inline_code"} <= kinds


async def test_empty_and_oversize_inputs_are_rejected():
    with pytest.raises(ValueError):
        await score_text("   ")
    with pytest.raises(ValueError):
        await score_text("x" * 200_001)


async def test_no_prose_is_exempt_for_every_bundle():
    bundles = ROOT / "src" / "plain_language_desk" / "rulesets"
    for name in ("faa-plain-language", "iso-24495", "asd-ste100", "din-8581"):
        report = await score_text("```python\nprint(1)\n```", bundles / name / "scorer.py", bar=80)
        assert report["exempt"] is True
        assert report["score"] is None
        assert report["band"] == "exempt"
        assert report["avg_sentence_words"] is None
        assert report["findings"] == []


async def test_49_words_exempt_and_50_words_scored():
    words_50 = ("The operator checks the valve before the team starts the pump. " * 5).strip()
    assert len(words_50.split()) == 55
    # Build exactly 49 and 50 words from short clean words.
    text_49 = " ".join(["The", "team", "checks", "the", "valve"] * 9 + ["today", "and", "then", "stops"])
    assert len(text_49.split()) == 49
    text_50 = text_49 + " now"
    assert len(text_50.split()) == 50
    report_49 = await score_text(text_49, bar=80)
    assert report_49["exempt"] is True and report_49["score"] is None
    report_50 = await score_text(text_50 + ".", bar=80)
    assert report_50["exempt"] is False and report_50["score"] is not None


async def test_every_finding_span_slices_to_its_evidence():
    text = (GOLDEN_DIR / "bad.md").read_text()
    report = await score_text(text, bar=80)
    assert report["findings"]
    for finding in report["findings"]:
        assert text[finding["start"]:finding["end"]] == finding["evidence"]
        assert finding["line"] >= 1 and finding["column"] >= 1
        assert "title" in finding and "suggestion" in finding and "citation" in finding


async def test_multiline_line_attribution():
    text = (
        "The operator checks the valve before the team starts the pump. The operator checks the valve before the team starts the pump. "
        "The operator checks the valve before the team starts the pump.\n"
        "The operator checks the valve before the team starts the pump. The operator checks the valve before the team starts the pump.\n"
        "The team shall check the valve and the pump today.\n"
    )
    report = await score_text(text, bar=80)
    shall = [f for f in report["findings"] if f["rule"] == "WS-04"]
    assert shall and shall[0]["line"] == 3
    assert shall[0]["evidence"].lower() == "shall"


def test_language_detection():
    assert detect_language("The operator checks the valve and the pump before work.")[0] == "en"
    assert detect_language("Der Bediener prüft das Ventil und die Pumpe vor der Arbeit.")[0] == "de"
    assert detect_language("Le lecteur doit comprendre le texte pour agir dans le contexte.")[0] == "fr"
    assert detect_language("这是一个很长的中文段落，用来测试服务。")[0] == "cjk"
    assert detect_language("x")[0] == "und"


async def test_house_acronyms_require_an_explicit_bundle_extension():
    text = ("The engineer uses RTX hardware for the daily check and the team records every result. " * 5).strip()
    report = await score_text(text, bar=80)
    assert any(f["rule"] == "WS-08" and "RTX" in f["evidence"] for f in report["findings"])
