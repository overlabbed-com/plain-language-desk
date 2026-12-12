"""Parity between the vendored scorer and the writing-standard original.

Re-vendored at WPS/1.4 on 2026-12-11 from the same single-machine original that
produced the 1.1 copy on 2026-10-31. Genericized again at import (the filename,
the private standard and ledger paths, the internal decision-engine name); the
goldens prove the genericization touched nothing behavioral.

1.4 exempts capitalised requirement keywords (SHALL, MUST), standards and
protocol designations (ISO, DIN, POSIX, TTL, GUI), POSIX signal names, and
verbatim quoted speech. On the three goldens its scores are identical to 1.1,
which is exactly why `test_upstream_differences_are_observable` exists: it pins
a text where 1.1 and 1.4 must disagree, so a silent revert to the old copy
cannot pass this suite.

If one of these fails, the scorer changed: re-vendor the copy, regenerate the
pins, and refresh the bundle prompts in the same PR. The vendor file is also
pinned by sha256 so an accidental edit fails before any score can drift.
"""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

VENDOR = (
    Path(__file__).resolve().parents[1] / "src" / "plain_language_desk" / "vendor" / "writing-score.py"
)
GOLDEN_DIR = (
    Path(__file__).resolve().parents[1] / "src" / "plain_language_desk" / "rulesets" / "faa-plain-language" / "golden"
)

VENDOR_SHA256 = "2e21e8ada629285710e8c32837349a2996da35c7d05ef41e88310314584db93c"
GOLDENS = {
    "clean.md": 95,
    "mid.md": 57,
    "bad.md": 29,
}

# Constructs 1.4 exempts and 1.1 does not: one requirement keyword, two
# standards designations, two technical initialisms, one product designator,
# and verbatim quoted speech.
DISCRIMINATOR = (
    "We SHALL retain the audit logs for a year. The ISO review asked for a TTL of "
    'thirty days. The GUI shows the same table. She said "the result was completely '
    'expected" and moved on. The router runs on an RTX laptop.'
)
# Scored by the 1.1 copy this repo shipped until 2026-12-11.
DISCRIMINATOR_SCORE_UNDER_1_1 = 79


def test_vendor_file_is_sha256_pinned():
    digest = hashlib.sha256(VENDOR.read_bytes()).hexdigest()
    assert digest == VENDOR_SHA256, (
        "vendored scorer changed; re-verify against the original, re-pin the hash, "
        "and refresh the bundle prompts in the same PR"
    )


def run_vendored(path: Path) -> dict:
    proc = subprocess.run(
        [sys.executable, str(VENDOR), "--file", str(path), "--json"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"vendored scorer failed: {proc.stderr[:300]}"
    return json.loads(proc.stdout)


def test_vendored_scorer_reports_the_version_the_service_expects():
    from plain_language_desk.scorer import EXPECTED_VERSION

    data = run_vendored(GOLDEN_DIR / "clean.md")
    assert data["version"] == EXPECTED_VERSION


def test_golden_scores_match_the_original():
    for name, expected in GOLDENS.items():
        data = run_vendored(GOLDEN_DIR / name)
        f = data["files"][0]
        assert f["score"] == expected, f"{name}: vendored {f['score']} != original {expected}"


def test_vendored_copy_produces_the_pinned_report_shape():
    data = run_vendored(GOLDEN_DIR / "mid.md")
    f = data["files"][0]
    assert f["score"] == 57
    assert len(f["findings"]) == 18
    assert set(f) >= {"file", "score", "doc_words", "avg_sentence_words", "findings", "version"}


def test_upstream_differences_are_observable(tmp_path):
    """The re-vendor has to change something, or the pin proves nothing.

    A text built from constructs 1.4 exempts must not carry a WS-04, WS-07 or
    WS-08 deduction. Under 1.1 the same text scores 79 — below the bar — so a
    regression to the old copy fails here on both the score and the rules.
    """
    path = tmp_path / "discriminator.md"
    path.write_text(DISCRIMINATOR)
    f = run_vendored(path)["files"][0]
    deducting = {x["rule"] for x in f["findings"] if x["deduction"] > 0}
    assert not deducting & {"WS-04", "WS-07", "WS-08"}, f"1.1-era exemptions missing: {deducting}"
    assert "WS-03" in deducting, "the fixture must still trigger a live rule"
    assert f["score"] > DISCRIMINATOR_SCORE_UNDER_1_1, (
        f"vendored copy scores {f['score']}, the 1.1 copy scored "
        f"{DISCRIMINATOR_SCORE_UNDER_1_1}: the exemptions are not applied"
    )
