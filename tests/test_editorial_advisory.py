"""The deterministic editorial-register advisory and its frozen rule pack."""

import json
from pathlib import Path

from plain_language_desk.editorial_advisory import (
    NOTICE,
    RULE_IDS,
    RULE_PACK,
    RULE_PACK_VERSION,
    build_block,
    find_findings,
)

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "evals" / "corpus"

EXPECTED_RULE_IDS = (
    "assistant-residue",
    "knowledge-limit-disclaimer",
    "stock-ai-phrasing",
    "staged-opener",
    "dramatic-closer",
    "borrowed-authority",
    "inflated-significance",
    "sales-language",
    "arguing-with-no-one",
    "fake-candid-opener",
    "not-x-not-y-fragment",
    "drama-question",
    "worth-noting-filler",
    "kicker-suspense",
    "imagine-a-world",
    "truth-is-simple-assertion",
)

FIXTURES = {
    "assistant-residue": (
        "Great question! Here is the summary.",
        "The operator recorded the result.",
    ),
    "knowledge-limit-disclaimer": (
        "As of my knowledge cutoff, the rule was different.",
        "The rule changed in March.",
    ),
    "stock-ai-phrasing": (
        "Let's delve into the intricate tapestry of the system.",
        "The team inspected the system.",
    ),
    "staged-opener": (
        "Let's dive in. The migration starts Friday.",
        "The migration starts Friday.",
    ),
    "dramatic-closer": (
        "We cut the wait in half. That's the real win.",
        "We cut the wait in half.",
    ),
    "borrowed-authority": (
        "Experts say the change is safe.",
        "The test report says the change is safe.",
    ),
    "inflated-significance": (
        "The release marks a pivotal moment for our team.",
        "The release adds offline editing.",
    ),
    "sales-language": (
        "The hotel is nestled in the heart of downtown.",
        "The hotel is on Main Street.",
    ),
    "arguing-with-no-one": (
        "I'm not saying we should skip testing.",
        "We should test the change first.",
    ),
    "fake-candid-opener": (
        "To be honest, the queue is slow.",
        "The queue is slow.",
    ),
    "not-x-not-y-fragment": (
        "Not a bug. Not a feature. Just a workaround.",
        "The workaround has no permanent fix.",
    ),
    "drama-question": (
        "The result? The logs were deleted.",
        "The logs were deleted.",
    ),
    "worth-noting-filler": (
        "It's worth noting that the cache expires at noon.",
        "The cache expires at noon.",
    ),
    "kicker-suspense": (
        "Here's the kicker: the backup also failed.",
        "The backup also failed.",
    ),
    "imagine-a-world": (
        "Imagine a world where every fix is instant.",
        "A fix could cut the delay.",
    ),
    "truth-is-simple-assertion": (
        "The truth is simple: we need more capacity.",
        "We need more capacity.",
    ),
}


def test_rule_pack_has_the_exact_sixteen_identifiers():
    assert RULE_IDS == EXPECTED_RULE_IDS
    assert set(FIXTURES) == set(RULE_IDS)
    assert RULE_PACK == "editorial-register"
    assert RULE_PACK_VERSION == "1.0.0"


def test_every_rule_positive_fixture_fires_and_benign_fixture_is_quiet():
    for rule_id, (positive, benign) in FIXTURES.items():
        assert rule_id in {item["rule"] for item in find_findings(positive)}, rule_id
        assert find_findings(benign) == [], rule_id


def test_findings_are_sorted_unique_and_span_exact():
    text = "Préface: Let's dive in. Then let's dive in again. Not a bug. Not a feature. Just work."
    findings = find_findings(text)
    assert findings == sorted(findings, key=lambda item: (item["start"], item["rule"]))
    assert len({(f["rule"], f["start"], f["end"]) for f in findings}) == len(findings)
    for finding in findings:
        assert text[finding["start"]:finding["end"]] == finding["evidence"]
        line = text.count("\n", 0, finding["start"]) + 1
        column = finding["start"] - text.rfind("\n", 0, finding["start"])
        assert (finding["line"], finding["column"]) == (line, column)


def test_search_ignores_quotations_inline_code_fences_and_tables():
    text = (
        "---\ntitle: Let's dive in\n---\n\n"
        'A quotation says, "Let\'s dive in." Then `let\'s dive in` is code.\n\n'
        "| let's dive in |\n|---|\n\n"
        "```text\nlet's dive in\n```\n\n"
        "Let's dive in now."
    )
    findings = find_findings(text)
    assert len(findings) == 1
    assert findings[0]["rule"] == "staged-opener"
    assert findings[0]["evidence"] == "Let's dive in"
    assert findings[0]["start"] == text.rindex("Let's dive in")


def test_search_includes_heading_and_list_text_with_original_offsets():
    text = "## Let's dive in\n\n- Let's dive in again.\n"
    findings = find_findings(text)
    assert [f["evidence"] for f in findings] == ["Let's dive in", "Let's dive in"]
    assert [f["line"] for f in findings] == [1, 3]


def test_excluded_style_traits_do_not_fire():
    text = (
        "The note has **bold** text, “curly quotes”, an em dash — and a well-documented "
        "method. The valve was replaced by the operator."
    )
    assert find_findings(text) == []


def test_block_has_required_shape_for_english():
    block = build_block("Let's dive in. The team checks the valve.", "en")
    assert block["status"] == "checked"
    assert block["advisory"] is True
    assert block["rule_pack"] == "editorial-register"
    assert block["rule_pack_version"] == "1.0.0"
    assert block["notice"] == NOTICE
    assert len(block["findings"]) == 1
    assert set(block["findings"][0]) == {
        "rule", "title", "message", "start", "end", "line", "column", "evidence",
    }
    assert "authorship" not in block["notice"].lower()


def test_block_is_not_applicable_for_a_german_document():
    block = build_block("Lass uns eintauchen und einen Blick darauf werfen.", "de")
    assert block["status"] == "not_applicable"
    assert block["reason_code"] == "language_unsupported"
    assert block["findings"] == []
    assert block["advisory"] is True


def _control_documents(splits: set[str]) -> list[dict]:
    manifest = json.loads((CORPUS / "manifest.json").read_text(encoding="utf-8"))
    return [
        item
        for item in manifest["items"]
        if item.get("mutation_type") is None and item.get("split") in splits
    ]


def test_frozen_control_documents_return_no_findings():
    pretest = _control_documents({"dev", "calibration"})
    held_out = _control_documents({"test"})
    assert len(pretest) == 88
    assert len(held_out) == 32
    for item in pretest + held_out:
        text = (CORPUS / item["snapshot_path"]).read_text(encoding="utf-8")
        assert find_findings(text) == [], item["id"]
