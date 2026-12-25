"""Deterministic meaning-preservation checks for rewrite candidates.

The check cannot prove semantic equivalence. It protects facts, literals,
structure, scope qualifiers, and modality that a rewrite must keep.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any

from .scoring_engine import ParsedDocument, parse_document, quote_spans

COMMON_CAPITAL_WORDS = {
    "The", "This", "That", "These", "Those", "It", "Its", "We", "You", "They",
    "He", "She", "I", "A", "An", "And", "But", "Or", "If", "When", "While",
    "Before", "After", "Because", "Although", "However", "Then", "There",
    "Here", "Every", "Each", "Some", "Many", "Most", "All", "No", "Not",
    "Do", "Does", "Did", "Is", "Are", "Was", "Were", "Be", "Been", "Being",
    "Have", "Has", "Had", "Can", "Could", "May", "Might", "Must", "Should",
    "Will", "Would", "Shall", "Use", "Keep", "Make", "Write", "Read", "Check",
    "Add", "Remove", "Return", "Report", "Score", "Improve", "For", "From",
    "With", "Without", "To", "In", "On", "At", "By", "As", "Of", "Into",
    "Der", "Die", "Das", "Ein", "Eine", "Und", "Oder", "Aber", "Wenn", "Mit",
    "Für", "Von", "Zu", "Den", "Dem", "Es", "Sie", "Wir", "Ich", "Nicht",
}

NUMBER_RE = re.compile(
    r"(?<![\w-])\$?\d+(?:[.,:/-]\d+)*"
    r"(?:\s?(?:%|ms|s|sec|seconds?|min|minutes?|h|hours?|days?|weeks?|"
    r"MB|GB|MiB|KiB|kHz|MHz|GHz|kg|km|mi|ft|UTC|PST|AM|PM))?",
    re.I,
)
CODE_SPAN_RE = re.compile(r"(`+)(.+?)\1")
URL_RE = re.compile(r"https?://[^\s)\]>\"']+")
MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)")
REF_DEF_RE = re.compile(r"^\s*\[[^\]]+\]:\s*(\S+)", re.M)
PATH_RE = re.compile(
    r"(?<![\w./])(?:/[\w@.+-]+){2,}(?:/[\w@.+-]+)?|"
    r"(?<![\w./])(?:\.{1,2}/)?(?:[\w@.+-]+/)+[\w@.+-]+"
)

MODAL_PATTERNS = [
    ("prohibition", re.compile(r"\b(?:may not|must not|mustn't|shall not|cannot|can't|not allowed to|not permitted to|darf nicht|darfst nicht|muss nicht)\b", re.I)),
    ("obligation", re.compile(r"\b(?:must|shall|required to|has to|have to|need to|needs to|is required|are required|muss|müssen|musst)\b", re.I)),
    ("recommendation", re.compile(r"\b(?:should|ought to|soll|sollen|sollte|sollten)\b", re.I)),
    ("permission", re.compile(r"\b(?:may|can|allowed to|permitted to|darf|dürfen)\b", re.I)),
    ("possibility", re.compile(r"\b(?:might|could|possibly|perhaps|maybe|könnte|könnten|vielleicht)\b", re.I)),
]
NEGATION_RE = re.compile(
    r"\b(?:not|no|never|without|unless|only|except|none|nobody|nothing|neither|nor|"
    r"cannot|can't|won't|don't|doesn't|didn't|isn't|aren't|wasn't|weren't|"
    r"nicht|kein|keine|keinen|keinem|keiner|keines|nichts|nie|ohne|niemand\w*)\b",
    re.I,
)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _fenced_blocks(raw: str) -> list[str]:
    lines = raw.splitlines()
    blocks: list[str] = []
    current: list[str] = []
    fence_char: str | None = None
    fence_len = 0
    for line in lines:
        match = re.match(r"^\s{0,3}(`{3,}|~{3,})(.*)$", line)
        if fence_char is None:
            if match:
                fence_char = match.group(1)[0]
                fence_len = len(match.group(1))
                current = [line]
            continue
        current.append(line)
        if match and match.group(1)[0] == fence_char and len(match.group(1)) >= fence_len and not match.group(2).strip():
            blocks.append("\n".join(current))
            current = []
            fence_char = None
            fence_len = 0
    if fence_char is not None:
        blocks.append("\n".join(current))
    return blocks


def _frontmatter(raw: str) -> str:
    stripped = raw.lstrip("\ufeff")
    if not (stripped.startswith("---\n") or stripped.startswith("---\r\n")):
        return ""
    lines = stripped.splitlines()
    for index in range(1, len(lines)):
        if lines[index].strip() in ("---", "..."):
            return "\n".join(lines[:index + 1])
    return ""


def _tables(raw: str) -> list[str]:
    tables: list[str] = []
    current: list[str] = []
    for line in raw.splitlines():
        if line.lstrip().startswith("|"):
            current.append(line)
        elif current:
            tables.append("\n".join(current))
            current = []
    if current:
        tables.append("\n".join(current))
    return tables


def _link_targets(raw: str) -> Counter:
    targets = Counter()
    for match in URL_RE.finditer(raw):
        targets[match.group(0).rstrip(".,;:")] += 1
    for match in MD_LINK_RE.finditer(raw):
        target = match.group(1)
        if not target.startswith(("http://", "https://", "#")):
            targets[target] += 1
    for match in REF_DEF_RE.finditer(raw):
        target = match.group(1)
        if not target.startswith(("http://", "https://", "#")):
            targets[target] += 1
    return targets


def _code_spans(raw: str) -> Counter:
    return Counter(match.group(2) for match in CODE_SPAN_RE.finditer(raw))


def _paths(raw: str) -> Counter:
    paths = Counter()
    for match in PATH_RE.finditer(raw):
        value = match.group(0)
        if "://" in value:
            continue
        paths[value] += 1
    return paths


def _prose_text(raw: str) -> str:
    doc = parse_document(raw)
    return " ".join(line.masked for line in doc.lines if line.kind in ("prose", "list", "heading"))


def _numbers(raw: str) -> Counter:
    return Counter(_normalize(match.group(0).lower()) for match in NUMBER_RE.finditer(_prose_text(raw)))


def _headings(doc: ParsedDocument) -> list[str]:
    return [heading.text.strip() for heading in doc.headings]


def _list_count(doc: ParsedDocument) -> int:
    return sum(1 for line in doc.lines if line.kind == "list")


def _named_entities(raw: str) -> set[str]:
    doc = parse_document(raw)
    prose = " ".join(line.masked for line in doc.lines if line.kind in ("prose", "list"))
    names: set[str] = set()
    # Multi-word title-case names and mixed-case or title-case names not common words.
    for match in re.finditer(r"\b[A-Z][a-zA-Z0-9]*(?:[A-Z][a-zA-Z0-9]*)+|\b[A-Z][a-z]+[A-Z][A-Za-z0-9]*\b", prose):
        names.add(match.group(0).lower())
    sentences = re.split(r"(?<=[.!?])\s+|\n+", prose)
    for sentence in sentences:
        tokens = re.findall(r"\b[A-Z][a-zA-Z0-9-]*\b", sentence)
        for index, token in enumerate(tokens):
            if token in COMMON_CAPITAL_WORDS or token.isupper():
                continue
            if index == 0 and not (index + 1 < len(tokens) and tokens[index + 1][:1].isupper()):
                continue
            names.add(token.lower())
    return names


def _modal_counts(text: str) -> dict[str, int]:
    lowered = text.lower()
    occupied: list[tuple[int, int]] = []
    counts: dict[str, int] = {}
    for name, pattern in MODAL_PATTERNS:
        count = 0
        for match in pattern.finditer(lowered):
            start, end = match.span()
            if any(start < used_end and end > used_start for used_start, used_end in occupied):
                continue
            occupied.append((start, end))
            count += 1
        counts[name] = count
    counts["negation"] = len(NEGATION_RE.findall(lowered))
    return counts


def _targeted_sentences(original: str, findings: list[dict[str, Any]]) -> set[int]:
    doc = parse_document(original)
    targeted: set[int] = set()
    for index, sentence in enumerate(doc.sentences):
        for finding in findings or []:
            if not finding.get("deduction"):
                continue
            start = finding.get("start")
            end = finding.get("end")
            if isinstance(start, int) and isinstance(end, int):
                if start < sentence.end and end > sentence.start:
                    targeted.add(index)
            elif finding.get("line") and finding["line"] == sentence.line:
                targeted.add(index)
    return targeted


def check_preservation(
    original: str,
    candidate: str,
    *,
    mode: str = "full",
    findings: list[dict[str, Any]] | None = None,
    protected_terms: list[str] | None = None,
) -> dict[str, Any]:
    """Compare candidate with original and return a binary preservation report."""
    checks = [
        "literals", "urls_links", "paths", "code_spans", "code_blocks",
        "quotations", "frontmatter", "tables", "headings", "list_items",
        "named_entities", "modality_negation", "protected_terms",
    ]
    if mode == "minimal":
        checks.append("minimal_edits")
    found: dict[str, int] = {}
    retained: dict[str, int] = {}
    dropped: list[dict[str, str]] = []
    changed: list[dict[str, str]] = []
    warnings: list[str] = []

    def hard(category: str, value: str, reason: str) -> None:
        dropped.append({"category": category, "value": value, "reason": reason})

    def warn(category: str, value: str, reason: str) -> None:
        warnings.append(f"{category}: {value}: {reason}")
        changed.append({"category": category, "value": value, "reason": reason})

    # Literal numbers and units.
    orig_numbers = _numbers(original)
    cand_numbers = _numbers(candidate)
    found["numbers_units"] = sum(orig_numbers.values())
    retained["numbers_units"] = sum(min(count, cand_numbers.get(token, 0)) for token, count in orig_numbers.items())
    for token, count in orig_numbers.items():
        if cand_numbers.get(token, 0) < count:
            hard("numbers_units", token, "original literal missing from candidate")
    for token, count in cand_numbers.items():
        if count > orig_numbers.get(token, 0):
            warn("numbers_units", token, "new literal introduced by candidate")

    # URLs and Markdown link targets.
    orig_urls = _link_targets(original)
    cand_urls = _link_targets(candidate)
    found["urls_links"] = sum(orig_urls.values())
    retained["urls_links"] = sum(min(count, cand_urls.get(token, 0)) for token, count in orig_urls.items())
    for token, count in orig_urls.items():
        if cand_urls.get(token, 0) < count:
            hard("urls_links", token, "link target missing from candidate")
    for token, count in cand_urls.items():
        if count > orig_urls.get(token, 0):
            hard("urls_links", token, "new link target introduced by candidate")

    # File paths.
    orig_paths = _paths(original)
    cand_paths = _paths(candidate)
    found["paths"] = sum(orig_paths.values())
    retained["paths"] = sum(min(count, cand_paths.get(token, 0)) for token, count in orig_paths.items())
    for token, count in orig_paths.items():
        if cand_paths.get(token, 0) < count:
            hard("paths", token, "path missing from candidate")
    for token, count in cand_paths.items():
        if count > orig_paths.get(token, 0):
            warn("paths", token, "new path introduced by candidate")

    # Inline code and fenced code blocks.
    orig_code = _code_spans(original)
    cand_code = _code_spans(candidate)
    found["code_spans"] = sum(orig_code.values())
    retained["code_spans"] = sum(min(count, cand_code.get(token, 0)) for token, count in orig_code.items())
    for token, count in orig_code.items():
        if cand_code.get(token, 0) < count:
            hard("code_spans", token, "inline code span changed or removed")
    for token, count in cand_code.items():
        if count > orig_code.get(token, 0):
            hard("code_spans", token, "new inline code span introduced")

    orig_blocks = _fenced_blocks(original)
    cand_blocks = _fenced_blocks(candidate)
    found["code_blocks"] = len(orig_blocks)
    retained["code_blocks"] = sum(1 for block in orig_blocks if block in cand_blocks)
    if Counter(orig_blocks) != Counter(cand_blocks):
        for block in orig_blocks:
            if block not in cand_blocks:
                hard("code_blocks", block.splitlines()[0][:80], "code block changed or removed")
        for block in cand_blocks:
            if block not in orig_blocks:
                hard("code_blocks", block.splitlines()[0][:80], "new code block introduced")

    # Front matter must be byte-identical.
    orig_fm = _frontmatter(original)
    cand_fm = _frontmatter(candidate)
    found["frontmatter"] = 1 if orig_fm else 0
    retained["frontmatter"] = 1 if orig_fm and orig_fm == cand_fm else 0
    if orig_fm != cand_fm:
        hard("frontmatter", "front matter", "front matter changed or removed")

    # Tables stay byte-identical.
    orig_tables = _tables(original)
    cand_tables = _tables(candidate)
    found["tables"] = len(orig_tables)
    retained["tables"] = sum(1 for table in orig_tables if table in cand_tables)
    if Counter(orig_tables) != Counter(cand_tables):
        for table in orig_tables:
            if table not in cand_tables:
                hard("tables", table.splitlines()[0][:80], "table changed or removed")
        for table in cand_tables:
            if table not in orig_tables:
                hard("tables", table.splitlines()[0][:80], "new table introduced")

    # Headings: the count must not shrink; renames are review items.
    orig_doc = parse_document(original)
    cand_doc = parse_document(candidate)
    orig_headings = _headings(orig_doc)
    cand_headings = _headings(cand_doc)
    found["headings"] = len(orig_headings)
    retained["headings"] = sum(1 for heading in orig_headings if heading in cand_headings)
    if len(cand_headings) < len(orig_headings):
        hard("headings", "heading count", "candidate has fewer headings than the original")
    for heading in orig_headings:
        if heading not in cand_headings:
            if not any(heading.lower() == other.lower() for other in cand_headings):
                warn("headings", heading[:80], "heading text changed")
    for heading in cand_headings:
        if heading not in orig_headings:
            warn("headings", heading[:80], "new heading introduced")

    # Quotation identity. Compare the normalised inner text, not just the
    # numbers and modal words that the checks above also see.
    orig_quotes = quote_spans(orig_doc)
    cand_quotes = quote_spans(cand_doc)
    found["quotations"] = len(orig_quotes)
    matched_candidates = [False] * len(cand_quotes)
    unmatched_quotes = []
    retained_quotes = 0
    for source_quote in orig_quotes:
        source_inner = _normalize(source_quote.inner)
        exact = next(
            (
                index
                for index, candidate_quote in enumerate(cand_quotes)
                if not matched_candidates[index]
                and _normalize(candidate_quote.inner) == source_inner
                and candidate_quote.opening == source_quote.opening
                and candidate_quote.closing == source_quote.closing
            ),
            None,
        )
        if exact is None:
            same_text = next(
                (
                    index
                    for index, candidate_quote in enumerate(cand_quotes)
                    if not matched_candidates[index]
                    and _normalize(candidate_quote.inner) == source_inner
                ),
                None,
            )
            if same_text is not None:
                matched_candidates[same_text] = True
                retained_quotes += 1
                warn("quotations", source_inner[:80], "quotation delimiters changed")
                continue
            unmatched_quotes.append(source_quote)
            continue
        matched_candidates[exact] = True
        retained_quotes += 1
    retained["quotations"] = retained_quotes

    leftover_candidates = matched_candidates.count(False)
    for source_quote in unmatched_quotes:
        value = _normalize(source_quote.inner)[:80] or "quotation"
        if leftover_candidates:
            leftover_candidates -= 1
            hard("quotations", value, "quotation wording changed")
        else:
            warn("quotations", value, "quotation removed from candidate")

    # List structure must not shrink.
    orig_lists = _list_count(orig_doc)
    cand_lists = _list_count(cand_doc)
    found["list_items"] = orig_lists
    retained["list_items"] = min(orig_lists, cand_lists)
    if cand_lists < orig_lists:
        hard("list_items", str(orig_lists), "candidate dropped list items")

    # Named entities.
    orig_names = _named_entities(original)
    cand_prose = _prose_text(candidate).lower()
    found["named_entities"] = len(orig_names)
    retained_names = 0
    for name in sorted(orig_names):
        if name in cand_prose:
            retained_names += 1
        else:
            hard("named_entities", name, "named entity missing from candidate")
    retained["named_entities"] = retained_names

    # Modality and negation strength.
    orig_modals = _modal_counts(_prose_text(original))
    cand_modals = _modal_counts(_prose_text(candidate))
    found["modality_negation"] = sum(orig_modals.values())
    retained_modals = sum(min(orig_modals[key], cand_modals[key]) for key in orig_modals)
    retained["modality_negation"] = retained_modals
    for key in orig_modals:
        if cand_modals[key] < orig_modals[key]:
            hard("modality_negation", key, f"{key} count dropped from {orig_modals[key]} to {cand_modals[key]}")
        elif cand_modals[key] > orig_modals[key]:
            hard("modality_negation", key, f"{key} count rose from {orig_modals[key]} to {cand_modals[key]}")

    # Protected request terms.
    terms = [term for term in (protected_terms or []) if term]
    found["protected_terms"] = len(terms)
    retained_terms = 0
    for term in terms:
        if term in candidate:
            retained_terms += 1
        else:
            hard("protected_terms", term, "protected term missing from candidate")
    retained["protected_terms"] = retained_terms

    # Minimal mode: every original sentence without a targeted finding stays unchanged.
    if mode == "minimal":
        targeted = _targeted_sentences(original, findings or [])
        cand_sentences = _normalize(" ".join(sentence.text for sentence in cand_doc.sentences))
        original_sentences = orig_doc.sentences
        found["minimal_edits"] = len(original_sentences) - len(targeted)
        unchanged = 0
        for index, sentence in enumerate(original_sentences):
            if index in targeted:
                continue
            if _normalize(sentence.text) in cand_sentences:
                unchanged += 1
            else:
                hard("minimal_edits", sentence.text[:80], "sentence without a targeted finding was changed")
        retained["minimal_edits"] = unchanged

    if dropped:
        status = "rejected"
    elif warnings:
        status = "needs_review"
    else:
        status = "verified"
    return {
        "status": status,
        "checks": checks,
        "found": found,
        "retained": retained,
        "dropped": dropped,
        "changed": changed,
        "warnings": warnings,
    }
