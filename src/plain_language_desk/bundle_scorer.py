"""CLI entrypoint used by bundle-owned scorer scripts."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .scoring_engine import EngineConfig, score_text_engine

DEFAULT_LANGUAGE = {
    "faa-plain-language": "en",
    "iso-24495": "en",
    "asd-ste100": "en",
    "din-8581": "de",
}


def _load_bundle_config(bundle_dir: Path, bundle_id: str, bar_override: int | None) -> EngineConfig:
    cfg_path = bundle_dir / "ruleset.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else {}
    language = cfg.get("language", "de" if bundle_id == "din-8581" else "en")
    bar = int(bar_override if bar_override is not None else cfg.get("bar", 80))
    if not 1 <= bar <= 100:
        raise ValueError("bar must be an integer from 1 through 100")
    exempt = int(cfg.get("exempt_below_words", 50))
    whitelist = cfg.get("acronym_whitelist", [])
    if not isinstance(whitelist, list) or any(not isinstance(item, str) for item in whitelist):
        raise ValueError("acronym_whitelist must be a list of strings")
    return EngineConfig(bundle_id=bundle_id, version=str(cfg.get("scorer", "")),
                        language=language, bar=bar, exempt_below_words=exempt,
                        acronym_whitelist=frozenset(whitelist))


def main(bundle_id: str, argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=f"Deterministic scorer for {bundle_id}")
    parser.add_argument("paths", nargs="*")
    parser.add_argument("--file", dest="files", action="append", default=[])
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--bar", type=int, default=None)
    args = parser.parse_args(argv)
    paths = args.files or args.paths
    if not paths:
        print("no files given", file=sys.stderr)
        return 2
    bundle_dir = Path(__file__).resolve().parent / "rulesets" / bundle_id
    try:
        config = _load_bundle_config(bundle_dir, bundle_id, args.bar)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"invalid ruleset config: {exc}", file=sys.stderr)
        return 2
    reports = []
    for path in paths:
        try:
            raw = Path(path).read_text(encoding="utf-8")
        except OSError as exc:
            print(f"unreadable file {path}: {exc}", file=sys.stderr)
            return 2
        report = score_text_engine(raw, config)
        report = {"file": path, **{k: v for k, v in report.items() if k != "file"}}
        reports.append(report)
        if not args.json:
            print(f"{path}: score {report['score']} ({report['band']})")
            for finding in report["findings"]:
                print(f"  - {finding['rule']} -{finding['deduction']} L{finding['line']}: {finding['message']}")
    if args.json:
        print(json.dumps({"version": config.version, "subjects": len(reports), "files": reports}))
    print(f"{len(reports)} file(s) scored", file=sys.stderr)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main("faa-plain-language"))
