"""Command-line scoring and CI gate for local files and directories."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
from pathlib import Path

from .errors import DeskError
from .ruleset import RulesetError, current, get_ruleset
from .scoring_engine import band_for, detect_language
from .scorer import score_text

SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__"}
EXTS = {".md", ".markdown", ".txt"}


def _expand(paths: list[str]) -> list[Path]:
    found: list[Path] = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            for root, dirs, names in os.walk(path):
                dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
                for name in sorted(names):
                    if Path(name).suffix.lower() in EXTS:
                        found.append(Path(root) / name)
        else:
            found.append(path)
    # Keep order but drop duplicates.
    seen = set()
    out = []
    for path in found:
        key = path.resolve()
        if key not in seen:
            seen.add(key)
            out.append(path)
    return out


async def _score_paths(args: argparse.Namespace) -> int:
    try:
        rs = get_ruleset(args.ruleset) if args.ruleset else current()
    except RulesetError as exc:
        print(f"ruleset error: {exc}", file=sys.stderr)
        return 2
    bar = args.bar if args.bar is not None else rs.bar
    if not 1 <= bar <= 100:
        print("bar must be an integer from 1 through 100", file=sys.stderr)
        return 2
    fail_under = args.fail_under if args.fail_under is not None else bar
    if not 0 <= fail_under <= 100:
        print("fail-under must be from 0 through 100", file=sys.stderr)
        return 2
    paths = _expand(args.paths)
    if not paths:
        print("no files to score", file=sys.stderr)
        return 2
    documents = []
    had_error = False
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            print(f"cannot read {path}: {exc}", file=sys.stderr)
            had_error = True
            continue
        detected, _script = detect_language(text)
        if detected in ("en", "de") and detected != rs.language:
            print(f"language mismatch: {path} detected {detected}, ruleset is {rs.language}", file=sys.stderr)
            had_error = True
            continue
        try:
            report = await score_text(text, rs.scorer_path, bar=bar, language=rs.language)
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"scoring failed for {path}: {exc}", file=sys.stderr)
            had_error = True
            continue
        report = {"path": str(path), **report}
        report["band"] = band_for(report["score"], bar)
        documents.append(report)
    scored = [doc for doc in documents if not doc.get("exempt") and doc.get("score") is not None]
    scores = sorted(doc["score"] for doc in scored)
    below = [doc for doc in scored if doc["score"] < fail_under]
    summary = {
        "ruleset": rs.ref,
        "bar": bar,
        "fail_under": fail_under,
        "count": len(documents),
        "scored_count": len(scored),
        "exempt_count": len(documents) - len(scored),
        "median": statistics.median(scores) if scores else None,
        "below_bar_count": len(below),
        "documents": documents,
    }
    if args.json:
        print(json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False))
    else:
        print(f"ruleset {rs.ref}, bar {bar}, fail-under {fail_under}")
        for doc in documents:
            if doc.get("exempt"):
                print(f"EXEMPT {doc['path']} ({doc.get('exempt_reason') or 'exempt'})")
            else:
                print(f"{doc['score']:3d} {doc['band']:9s} {doc['path']}")
        if scored:
            print(f"scored {len(scored)}, exempt {summary['exempt_count']}, median {summary['median']}, below threshold {len(below)}")
    if had_error:
        return 2
    return 1 if below else 0


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if raw_args and raw_args[0] == "eval":
        from .evals import main as eval_main
        return eval_main(raw_args[1:])
    parser = argparse.ArgumentParser(prog="plain-language-desk", description="Score prose locally and gate CI.")
    sub = parser.add_subparsers(dest="command", required=True)
    score = sub.add_parser("score", help="score files or directories")
    score.add_argument("paths", nargs="+")
    score.add_argument("--ruleset", default=None)
    score.add_argument("--bar", type=int, default=None)
    score.add_argument("--fail-under", dest="fail_under", type=int, default=None)
    score.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "score":
        return asyncio.run(_score_paths(args))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
