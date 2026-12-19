#!/usr/bin/env python3
"""Deterministic scorer for the faa-plain-language bundle (shared scoring engine)."""

import sys
from pathlib import Path

try:
    from plain_language_desk.bundle_scorer import main
except ModuleNotFoundError:  # source checkout without the package on PYTHONPATH
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from plain_language_desk.bundle_scorer import main

if __name__ == "__main__":
    raise SystemExit(main("faa-plain-language"))
