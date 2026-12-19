"""Safe subprocess wrapper around the bundle-owned deterministic scorers."""

from __future__ import annotations

import asyncio
import json
import os
import resource
import signal
import sys
import tempfile
from pathlib import Path
from typing import Any

from .scoring_engine import band_for
from .runtime import concurrency_slot

VENDOR_SCORER = Path(__file__).parent / "vendor" / "writing-score.py"
DEFAULT_BUNDLE_SCORER = Path(__file__).parent / "rulesets" / "faa-plain-language" / "scorer.py"
EXPECTED_VERSION = "WPS/1.4"
MAX_TEXT_CHARS = 200_000
MAX_SCORER_OUTPUT_BYTES = 8 * 1024 * 1024
MAX_SCORER_STDERR_BYTES = 256 * 1024


def _scorer_timeout() -> float:
    raw = os.environ.get("SCORER_TIMEOUT", "60").strip()
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError("SCORER_TIMEOUT must be a positive number") from exc
    if not 0 < value <= 300:
        raise ValueError("SCORER_TIMEOUT must be between 0 and 300 seconds")
    return value


def band(score: int | None, bar: int = 80) -> str:
    return band_for(score, bar)


def _minimal_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for key in ("PATH", "LANG", "LC_ALL", "PYTHONPATH", "TMPDIR"):
        if key in os.environ:
            env[key] = os.environ[key]
    env.setdefault("PATH", os.defpath)
    env.setdefault("LANG", "C.UTF-8")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _limit_resources(timeout: float):
    def apply() -> None:
        try:
            cpu = max(1, int(timeout + 2))
            resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
        except (ValueError, OSError):
            pass
        try:
            limit = 768 * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        except (ValueError, OSError):
            pass
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
        except (ValueError, OSError):
            pass
        try:
            resource.setrlimit(resource.RLIMIT_FSIZE, (16 * 1024 * 1024, 16 * 1024 * 1024))
        except (ValueError, OSError):
            pass
    return apply


async def _read_capped(stream: asyncio.StreamReader, limit: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await stream.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise RuntimeError("scorer output exceeded limit")
        chunks.append(chunk)
    return b"".join(chunks)


def _kill_group(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except ProcessLookupError:
            pass


def _close_pipes(proc: asyncio.subprocess.Process) -> None:
    transport = getattr(proc, "_transport", None)
    if transport is not None:
        try:
            transport.close()
        except Exception:
            pass


async def _run_scorer(script: str, temp_name: str, bar: int, timeout: float) -> tuple[bytes, bytes]:
    kwargs: dict[str, Any] = {}
    if os.name == "posix":
        kwargs["start_new_session"] = True
        kwargs["preexec_fn"] = _limit_resources(timeout)
    async with concurrency_slot("scores"):
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            script,
            "--file",
            temp_name,
            "--json",
            "--bar",
            str(bar),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_minimal_env(),
            cwd=tempfile.gettempdir(),
            **kwargs,
        )
        try:
            out_task = asyncio.create_task(_read_capped(proc.stdout, MAX_SCORER_OUTPUT_BYTES))
            err_task = asyncio.create_task(_read_capped(proc.stderr, MAX_SCORER_STDERR_BYTES))
            try:
                out, err = await asyncio.wait_for(asyncio.gather(out_task, err_task), timeout=timeout)
            except asyncio.TimeoutError:
                out_task.cancel()
                err_task.cancel()
                _kill_group(proc)
                _close_pipes(proc)
                await proc.wait()
                raise RuntimeError("scorer timed out")
            except asyncio.CancelledError:
                out_task.cancel()
                err_task.cancel()
                _kill_group(proc)
                _close_pipes(proc)
                await proc.wait()
                raise
            except Exception:
                out_task.cancel()
                err_task.cancel()
                _kill_group(proc)
                _close_pipes(proc)
                await proc.wait()
                raise
            rc = await proc.wait()
            if rc != 0:
                raise RuntimeError(f"scorer failed rc={rc}: {err.decode(errors='replace')[:300]}")
            return out, err
        finally:
            if proc.returncode is None:
                try:
                    proc._transport.close()
                except Exception:
                    pass
                _kill_group(proc)
                try:
                    await proc.wait()
                except ProcessLookupError:
                    pass


async def score_text(
    text: str,
    scorer_path: Path | None = None,
    bar: int = 80,
    *,
    language: str | None = None,
) -> dict[str, Any]:
    """Run one bundle scorer safely and return the normalized report."""
    if not text or not text.strip():
        raise ValueError("text must not be empty")
    if len(text) > MAX_TEXT_CHARS:
        raise ValueError(f"text exceeds the {MAX_TEXT_CHARS} character cap")
    if not isinstance(bar, int) or not 1 <= bar <= 100:
        raise ValueError("bar must be an integer from 1 through 100")
    timeout = _scorer_timeout()
    script = str(Path(scorer_path).resolve()) if scorer_path else str(DEFAULT_BUNDLE_SCORER.resolve())
    fh = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8")
    try:
        fh.write(text)
        fh.close()
        out, _err = await _run_scorer(script, fh.name, bar, timeout)
        try:
            parsed = json.loads(out)
        except json.JSONDecodeError as exc:
            raise RuntimeError("scorer returned invalid JSON") from exc
        files = parsed.get("files") if isinstance(parsed, dict) else None
        if not isinstance(files, list) or not files:
            raise RuntimeError("scorer returned no report")
        report = files[0]
        if not isinstance(report, dict):
            raise RuntimeError("scorer returned malformed report")
        required = ("score", "version", "findings")
        if any(key not in report for key in required):
            raise RuntimeError("scorer report missing required fields")
        if report["score"] is not None and not isinstance(report["score"], int):
            raise RuntimeError("scorer returned non-integer score")
        if not isinstance(report["findings"], list):
            raise RuntimeError("scorer returned malformed findings")
        score = report["score"]
        if score is not None and not 0 <= score <= 100:
            raise RuntimeError("scorer returned an out-of-range score")
        normalized_findings = []
        for finding in report["findings"]:
            if not isinstance(finding, dict) or not {"rule", "deduction", "line", "evidence"} <= set(finding):
                raise RuntimeError("scorer returned malformed finding")
            normalized_findings.append(finding)
        avg = report.get("avg_sentence_words")
        return {
            "version": report["version"],
            "score": score,
            "band": band_for(score, bar),
            "exempt": bool(report.get("exempt", score is None)),
            "exempt_reason": report.get("exempt_reason"),
            "words": report.get("doc_words", report.get("words")),
            "avg_sentence_words": avg,
            "findings": normalized_findings,
            "excluded_regions": report.get("excluded_regions", []),
        }
    finally:
        try:
            os.unlink(fh.name)
        except OSError:
            pass
