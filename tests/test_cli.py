"""Batch and CI-gate CLI uses the same scoring engine."""

import json
import shutil
from pathlib import Path

from plain_language_desk.cli import main

ROOT = Path(__file__).resolve().parents[1]
BAD = ROOT / "src" / "plain_language_desk" / "rulesets" / "faa-plain-language" / "golden" / "bad.md"
CLEAN = ("The operator checks the valve before the team starts the pump. " * 6).strip()


def test_cli_scores_directory_fails_on_bad_document(tmp_path, capsys):
    (tmp_path / "clean.md").write_text(CLEAN)
    shutil.copy(BAD, tmp_path / "bad.md")
    (tmp_path / "code.md").write_text("```python\nprint(1)\n```\n")
    code = main(["score", str(tmp_path), "--json"])
    output = json.loads(capsys.readouterr().out)
    assert code == 1
    assert output["count"] == 3
    assert output["exempt_count"] == 1
    assert output["below_bar_count"] == 1
    by_path = {Path(doc["path"]).name: doc for doc in output["documents"]}
    assert by_path["clean.md"]["score"] == 100
    assert by_path["bad.md"]["score"] == 29
    assert by_path["code.md"]["band"] == "exempt"


def test_cli_passes_clean_directory_and_fail_under(tmp_path, capsys):
    (tmp_path / "clean.md").write_text(CLEAN)
    assert main(["score", str(tmp_path), "--json"]) == 0
    capsys.readouterr()
    assert main(["score", str(tmp_path), "--fail-under", "101"]) == 2
    capsys.readouterr()
    assert main(["score", str(tmp_path)]) == 0
    assert "scored 1" in capsys.readouterr().out


def test_cli_missing_file_is_an_error(tmp_path, capsys):
    assert main(["score", str(tmp_path / "missing.md")]) == 2
    caption = capsys.readouterr()
    assert "cannot read" in caption.err
