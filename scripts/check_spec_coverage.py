#!/usr/bin/env python3
"""Verify that every gap maps to a requirement and every requirement is supported."""

import argparse
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ALLOWED_SEVERITIES = {"Critical", "High", "Medium", "Low"}
ALLOWED_LENSES = {"Internal consistency", "Stated obligations", "External benchmark"}
EXPECTED_PATH_REQUIREMENTS = {
    "R-29": "Path 1",
    "R-30": "Path 2",
    "R-31": "Path 2",
    "R-32": "Path 3",
    "R-33": "Path 4",
    "R-34": "Path 5",
    "R-35": "Path 6",
}


def _strip_fences(text: str) -> str:
    """Blank fenced code blocks while keeping line structure."""
    out = []
    fence = None
    for line in text.splitlines(keepends=True):
        bare = line.rstrip("\n")
        if fence is None:
            match = re.match(r"^[ ]{0,3}(`{3,}|~{3,})", bare)
            if match:
                fence = match.group(1)
                out.append("\n" if line.endswith("\n") else "")
                continue
            out.append(line)
            continue
        closing = rf"^[ ]{{0,3}}{re.escape(fence[0])}{{{len(fence)},}}[ \t]*$"
        if re.match(closing, bare):
            fence = None
        out.append("\n" if line.endswith("\n") else "")
    return "".join(out)


def _substantive_covers(value: str) -> bool:
    clean = value.strip().strip("`*")
    if len(clean) < 8 or len(clean.split()) < 3:
        return False
    if re.fullmatch(r"(?i)(tbd|todo|n/?a|none|pending|placeholder|<[^>]+>)", clean):
        return False
    return not (clean.startswith("<") and clean.endswith(">"))


def parse_spec_with_paths(text: str, strict_paths: bool = False):
    text = _strip_fences(text.replace("\r\n", "\n").replace("\r", "\n"))
    errors = []

    gaps = {}
    for match in re.finditer(
        r"^#### (G-\d+) — (.*?) \((Critical|High|Medium|Low)\)$", text, re.M
    ):
        gap, title, severity = match.groups()
        if gap in gaps:
            errors.append(f"duplicate gap definition: {gap}")
        gaps[gap] = {"title": title, "severity": severity, "lenses": set()}

    for match in re.finditer(
        r"^#### (G-\d+) — .*? \((?:Critical|High|Medium|Low)\)\n\n"
        r"\*\*Baseline lenses:\*\* ([^\n]+?)(?:\.)?$",
        text,
        re.M,
    ):
        gap, lenses = match.groups()
        values = {item.strip() for item in lenses.split(";") if item.strip()}
        if not values or not values <= ALLOWED_LENSES:
            errors.append(f"{gap}: invalid baseline lenses: {sorted(values)}")
        if gap in gaps:
            gaps[gap]["lenses"] = values

    requirements = {}
    for match in re.finditer(
        r"^#### (R-\d+) — (.*?) \((Gate \d)\)$", text, re.M
    ):
        req, title, gate = match.groups()
        if req in requirements:
            errors.append(f"duplicate requirement definition: {req}")
        requirements[req] = {"title": title, "gate": gate, "covers": set()}

    for req in requirements:
        block_match = re.search(
            rf"^#### {re.escape(req)} — .*?\n(.*?)(?=^#### R-\d+ — |^### |\Z)",
            text,
            re.M | re.S,
        )
        if not block_match:
            errors.append(f"{req}: missing requirement section")
            continue
        block = _strip_fences(block_match.group(1))
        covers = re.search(r"^\*\*Covers:\*\* ([^\n]+)$", block, re.M)
        if not covers:
            errors.append(f"{req}: missing Covers line")
        else:
            ids = set(re.findall(r"G-\d+", covers.group(1)))
            requirements[req]["covers"] = ids
            if not ids:
                errors.append(f"{req}: Covers lists no gaps")
        req_block = re.search(r"\*\*Requirements\.\*\*\n(.*?)\*\*Acceptance checks\.\*\*", block, re.S)
        acc_block = re.search(r"\*\*Acceptance checks\.\*\*\n(.*)\Z", block, re.S)
        req_bullets = re.findall(r"^[ ]{0,3}- .+$", req_block.group(1), re.M) if req_block else []
        acc_bullets = re.findall(r"^[ ]{0,3}- .+$", acc_block.group(1), re.M) if acc_block else []
        if not req_bullets:
            errors.append(f"{req}: no normative requirement bullets")
        if not acc_bullets:
            errors.append(f"{req}: no acceptance checks")
        for gap in requirements[req]["covers"]:
            if gap not in gaps:
                errors.append(f"{req}: covers unknown gap {gap}")

    path_requirements = {}
    for match in re.finditer(
        r"^#### (R-\d+) — (.*?) \((Path \d)\)[ \t]*$", text, re.M
    ):
        req, title, path = match.groups()
        if req in requirements or req in path_requirements:
            errors.append(f"duplicate requirement definition: {req}")
        path_requirements[req] = {"title": title, "path": path}

    for req in path_requirements:
        block_match = re.search(
            rf"^#### {re.escape(req)} — .*?\n(.*?)(?=^#### R-\d+ — |^### |\Z)",
            text,
            re.M | re.S,
        )
        if not block_match:
            errors.append(f"{req}: missing requirement section")
            continue
        block = _strip_fences(block_match.group(1))
        covers = re.search(r"^\*\*Covers:\*\* ([^\n]+)$", block, re.M)
        if not covers or not _substantive_covers(covers.group(1)):
            errors.append(f"{req}: missing Covers line")
        req_block = re.search(r"\*\*Requirements\.\*\*\n(.*?)\*\*Acceptance checks\.\*\*", block, re.S)
        acc_block = re.search(r"\*\*Acceptance checks\.\*\*\n(.*)\Z", block, re.S)
        req_bullets = re.findall(r"^[ ]{0,3}- .+$", req_block.group(1), re.M) if req_block else []
        acc_bullets = re.findall(r"^[ ]{0,3}- .+$", acc_block.group(1), re.M) if acc_block else []
        if not req_bullets:
            errors.append(f"{req}: no normative requirement bullets")
        if not acc_bullets:
            errors.append(f"{req}: no acceptance checks")

    for line_number, line in enumerate(text.splitlines(), 1):
        match = re.match(r"^#### (R-\d+) — ", line)
        if match and match.group(1) not in requirements and match.group(1) not in path_requirements:
            errors.append(
                f"unclassified or malformed requirement heading for {match.group(1)} at line {line_number}"
            )
    for req, expected_path in EXPECTED_PATH_REQUIREMENTS.items():
        if req in path_requirements and path_requirements[req]["path"] != expected_path:
            errors.append(f"{req}: expected {expected_path}, got {path_requirements[req]['path']}")
        elif strict_paths and req not in path_requirements:
            errors.append(f"missing paths-forward requirement: {req}")
    for req in sorted(set(path_requirements) - set(EXPECTED_PATH_REQUIREMENTS)):
        errors.append(f"unexpected paths-forward requirement: {req}")

    idx_start = text.find("### Risk-ordered gap index")
    idx_end = text.find("### A.", idx_start)
    index_rows = {}
    if idx_start == -1 or idx_end == -1:
        errors.append("missing risk-ordered gap index")
    else:
        index = text[idx_start:idx_end]
        for match in re.finditer(
            r"^\| (\d+) \| (G-\d+) \| (Critical|High|Medium|Low) \| ([^|]+) \| ([^|]+) \|$",
            index,
            re.M,
        ):
            rank, gap, severity, lenses, title = match.groups()
            rank = int(rank)
            if rank in index_rows:
                errors.append(f"duplicate risk rank: {rank}")
            index_rows[rank] = (gap, severity, lenses.strip(), title.strip())
            if gap not in gaps:
                errors.append(f"risk index names unknown gap {gap}")
                continue
            if gaps[gap]["severity"] != severity:
                errors.append(f"{gap}: risk index severity differs from heading")
            if gaps[gap]["title"] != title.strip():
                errors.append(f"{gap}: risk index title differs from heading")
            idx_lenses = {item.strip() for item in lenses.split(";") if item.strip()}
            if idx_lenses != gaps[gap]["lenses"]:
                errors.append(f"{gap}: risk index lenses differ from heading")
        ranks = sorted(index_rows)
        if ranks != list(range(1, len(gaps) + 1)):
            errors.append(f"risk index ranks are not contiguous 1..{len(gaps)}")
        indexed_gaps = {row[0] for row in index_rows.values()}
        if indexed_gaps != set(gaps):
            errors.append(
                f"risk index gaps differ from definitions: missing={sorted(set(gaps) - indexed_gaps)} "
                f"extra={sorted(indexed_gaps - set(gaps))}"
            )

    matrix_start = text.find("### 4.5 Traceability matrix")
    matrix_end = text.find("### 4.6", matrix_start)
    matrix = {}
    if matrix_start == -1 or matrix_end == -1:
        errors.append("missing traceability matrix")
    else:
        block = text[matrix_start:matrix_end]
        for match in re.finditer(
            r"^\| (G-\d+) \| (Critical|High|Medium|Low) \| ([^|]+) \| ([^|]+) \|$",
            block,
            re.M,
        ):
            gap, severity, reqs, _verification = match.groups()
            refs = set(re.findall(r"R-\d+", reqs))
            if gap in matrix:
                errors.append(f"duplicate traceability row: {gap}")
            matrix[gap] = (severity, refs)
            if gap not in gaps:
                errors.append(f"traceability matrix names unknown gap {gap}")
                continue
            if gaps[gap]["severity"] != severity:
                errors.append(f"{gap}: traceability severity differs from heading")
            if not refs:
                errors.append(f"{gap}: no requirement in traceability row")
            for req in refs:
                if req not in requirements:
                    errors.append(f"{gap}: unknown requirement {req}")
                elif gap not in requirements[req]["covers"]:
                    errors.append(f"{gap}: mapped to {req} but absent from its Covers")

    covered_gaps = set()
    for req, meta in requirements.items():
        covered_gaps |= meta["covers"]
    unaddressed = sorted(set(gaps) - covered_gaps)
    unknown_covered = sorted(covered_gaps - set(gaps))
    supported_reqs = {req for _, refs in matrix.values() for req in refs}
    unsupported = sorted(set(requirements) - supported_reqs)
    for gap in unaddressed:
        errors.append(f"{gap}: defined but not covered by a requirement")
    for gap in unknown_covered:
        errors.append(f"{gap}: covered but not defined")
    for req in unsupported:
        errors.append(f"{req}: no traceability row maps a gap to it")

    return gaps, requirements, matrix, errors, unaddressed, unsupported, path_requirements


def parse_spec(text: str):
    gaps, requirements, matrix, errors, unaddressed, unsupported, _path_requirements = (
        parse_spec_with_paths(text, strict_paths=False)
    )
    return gaps, requirements, matrix, errors, unaddressed, unsupported


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "spec",
        nargs="?",
        default="docs/plain-language-desk-gap-analysis-and-spec.md",
        help="specification path",
    )
    parser.add_argument("--log", help="write the coverage result to this file")
    parser.add_argument(
        "--require-paths",
        action="store_true",
        help="require the exact R-29 through R-35 paths-forward requirements (CI)",
    )
    args = parser.parse_args()

    path = Path(args.spec)
    if not path.is_file():
        print(f"FAIL: spec not found: {path}", file=sys.stderr)
        return 1
    text = path.read_text(encoding="utf-8")
    gaps, requirements, matrix, errors, unaddressed, unsupported, path_requirements = (
        parse_spec_with_paths(text, strict_paths=args.require_paths)
    )
    ok = not errors and not unaddressed and not unsupported
    now = datetime.now(timezone.utc)
    pacific = now.astimezone(ZoneInfo("America/Los_Angeles"))
    lines = [
        "Plain-Language Desk specification coverage check",
        f"spec: {path}",
        f"run: {now.strftime('%Y-%m-%d %H:%M:%S UTC')} ({pacific.strftime('%Y-%m-%d %I:%M %p %Z')})",
        f"findings_defined: {len(gaps)}",
        f"findings_in_risk_index: {len(gaps)}",
        f"findings_in_traceability_matrix: {len(matrix)}",
        f"findings_unaddressed: {len(unaddressed)}",
        f"requirements_defined: {len(requirements)}",
        f"requirements_supported: {len({r for _, refs in matrix.values() for r in refs})}",
        f"requirements_unsupported: {len(unsupported)}",
        f"paths_forward_requirements_defined: {len(path_requirements)}",
        "errors:",
    ]
    if errors:
        lines.extend(f"  - {item}" for item in errors)
    else:
        lines.append("  - none")
    lines.append(f"result: {'PASS' if ok else 'FAIL'}")
    report = "\n".join(lines) + "\n"
    print(report, end="")
    if args.log:
        Path(args.log).write_text(report, encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
