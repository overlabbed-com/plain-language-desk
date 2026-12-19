"""Subprocess isolation, argv-only execution, and secret scrubbing."""

import asyncio
import json
from pathlib import Path

import pytest

from plain_language_desk.scorer import _minimal_env, score_text

ROOT = Path(__file__).resolve().parents[1]
SCORER = ROOT / "src" / "plain_language_desk" / "scorer.py"


def test_scorer_uses_exec_argv_never_a_shell():
    source = SCORER.read_text()
    assert "create_subprocess_exec(" in source
    for banned in ("shell=True", "os.system", "subprocess.run", "subprocess.Popen"):
        assert banned not in source


def test_scorer_uses_current_interpreter_and_process_group():
    source = SCORER.read_text()
    assert "sys.executable" in source
    assert "start_new_session" in source
    assert "os.killpg" in source
    assert "env=_minimal_env()" in source


def test_minimal_environment_excludes_secrets(monkeypatch):
    monkeypatch.setenv("INFERENCE_API_KEY", "secret-key")
    monkeypatch.setenv("AUTH_TOKEN", "secret-token")
    monkeypatch.setenv("PROBE_SECRET", "secret-probe")
    env = _minimal_env()
    assert "secret-key" not in env.values()
    assert "secret-token" not in env.values()
    assert "secret-probe" not in env.values()
    assert not {"INFERENCE_API_KEY", "AUTH_TOKEN", "PROBE_SECRET"} & set(env)


@pytest.mark.asyncio
async def test_child_cannot_read_parent_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("PROBE_SECRET", "dummy-secret-from-parent")
    script = tmp_path / "probe_scorer.py"
    script.write_text(
        "import argparse, json, os\n"
        "ap=argparse.ArgumentParser(); ap.add_argument('--file'); ap.add_argument('--json', action='store_true'); ap.add_argument('--bar', type=int, default=80)\n"
        "a=ap.parse_args()\n"
        "value=os.environ.get('PROBE_SECRET','MISSING')\n"
        "print(json.dumps({'files':[{'file':a.file,'score':100,'version':'PROBE/1.0','doc_words':60,'avg_sentence_words':10,'findings':[],'probe':value}]}))\n"
    )
    report = await score_text("hello " * 60, script, bar=80)
    # The wrapper does not expose unknown fields; the probe proves the parent env
    # was not inherited by checking the dummy scorer cannot see PROBE_SECRET.
    assert report["score"] == 100
    # Run the script directly with the same minimal env to confirm it reports MISSING.
    import subprocess, sys, tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as fh:
        fh.write("hello " * 60)
        name = fh.name
    try:
        proc = subprocess.run([sys.executable, str(script), "--file", name, "--json"],
                              capture_output=True, text=True, env=_minimal_env(), check=True)
        assert json.loads(proc.stdout)["files"][0]["probe"] == "MISSING"
    finally:
        Path(name).unlink(missing_ok=True)


@pytest.mark.asyncio
async def test_oversize_scorer_output_is_rejected(tmp_path):
    script = tmp_path / "loud_scorer.py"
    script.write_text(
        "import argparse\n"
        "ap=argparse.ArgumentParser(); ap.add_argument('--file'); ap.add_argument('--json', action='store_true'); ap.add_argument('--bar', type=int, default=80)\n"
        "a=ap.parse_args()\n"
        "print('x' * (9 * 1024 * 1024))\n"
    )
    with pytest.raises(RuntimeError):
        await score_text("hello " * 60, script, bar=80)
