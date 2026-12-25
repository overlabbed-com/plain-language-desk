"""Shared deterministic scoring engine for all ruleset bundles.

One parser, one sentence splitter, one report shape. Bundle modules supply
rule data; this module keeps source offsets so every finding points at the
exact text in the submitted document.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from .rule_examples import RULE_EXAMPLES

# ---------------------------------------------------------------------------
# Shared word and sentence helpers


GENERIC_HEADINGS = {
    "general", "overview", "introduction", "misc", "other", "summary",
    "background", "details", "notes", "information", "content", "purpose",
    "conclusion", "appendix",
}
FAA_GENERIC_HEADINGS = GENERIC_HEADINGS | {"training", "transfer"}

WORD_RE = {
    "en": re.compile(r"[A-Za-z0-9'/-]+"),
    "de": re.compile(r"[\w'-]+", re.UNICODE),
}


def words(text: str, language: str = "en") -> list[str]:
    return WORD_RE.get(language, WORD_RE["en"]).findall(text)


def words_for(text: str, language: str = "en") -> list[str]:
    return words(text, language)


_QUOTE_PAIR_RE = re.compile(r'"[^"]*"|“[^”]*”')


def mask_quotes(text: str) -> str:
    """Blank double-quoted spans while preserving character positions."""
    out = _QUOTE_PAIR_RE.sub(lambda m: " " * len(m.group(0)), text)
    if '"' not in out:
        return out
    mark = out.rindex('"')
    if not out[mark + 1:].strip():
        return " " * len(out)
    return out[:mark] + " " * (len(out) - mark)


def _line_column(raw: str, offset: int) -> tuple[int, int]:
    offset = max(0, min(offset, len(raw)))
    line = raw.count("\n", 0, offset) + 1
    prev = raw.rfind("\n", 0, offset)
    column = offset - prev
    return line, column


# ---------------------------------------------------------------------------
# Markdown parsing with exact source mapping


@dataclass
class SourceLine:
    no: int
    raw: str
    start: int
    masked: str
    kind: str = "prose"


@dataclass
class Block:
    kind: str
    start_line: int
    text: str
    char_map: list[int]


@dataclass
class Sentence:
    text: str
    masked: str
    block: Block
    block_start: int
    block_end: int
    start: int
    end: int
    line: int
    column: int

    def span(self) -> tuple[int, int]:
        return self.start, self.end

    def raw_span_for(self, local_start: int, local_end: int) -> tuple[int, int]:
        bs = self.block_start + local_start
        be = self.block_start + local_end
        bs = max(0, min(bs, len(self.block.text)))
        be = max(bs, min(be, len(self.block.text)))
        if bs >= len(self.block.char_map):
            offset = self.block.char_map[-1] + 1 if self.block.char_map else self.start
            return offset, offset
        start = self.block.char_map[bs]
        if be - 1 < len(self.block.char_map):
            end = self.block.char_map[be - 1] + 1
        else:
            end = self.block.char_map[-1] + 1
        return start, max(start, end)


@dataclass
class TextSpan:
    start: int
    end: int
    line: int
    column: int
    text: str


@dataclass(frozen=True)
class QuoteSpan:
    start: int
    end: int
    inner: str
    opening: str
    closing: str


@dataclass
class ParsedDocument:
    raw: str
    lines: list[SourceLine]
    blocks: list[Block]
    sentences: list[Sentence]
    headings: list[TextSpan]
    excluded_regions: list[dict[str, Any]]


_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")
_ATX_RE = re.compile(r"^(\s{0,3})(#{1,6})(\s+)(.*)$")
_SETEXT_RE = re.compile(r"^\s{0,3}(=+|-+)\s*$")
_LIST_RE = re.compile(r"^(\s*)([-*+]|\d+[.)])(\s+)(.*)$")
_HR_RE = re.compile(r"^\s*([-*_])(?:\s*\1){2,}\s*$")
_BLOCKQUOTE_RE = re.compile(r"^(\s*(?:>\s?)+)")
_LINKDEF_RE = re.compile(r"^\s*\[[^\]]+\]:\s*\S+")
_INLINE_CODE_RE = re.compile(r"(`+)(.+?)\1")
_LINK_RE = re.compile(r"!?\[([^\]]*)\]\(([^)]*)\)")
_REF_LINK_RE = re.compile(r"!?\[([^\]]*)\]\[[^\]]*\]")
_AUTOLINK_RE = re.compile(r"<(https?://[^>]+)>")
_URL_RE = re.compile(r"https?://\S+")
_HTML_TAG_RE = re.compile(r"<[^>\n]+>")


def _mask_range(chars: list[str], start: int, end: int) -> None:
    for i in range(max(0, start), min(len(chars), end)):
        if chars[i] not in "\r\n":
            chars[i] = " "


def _mask_comments(raw: str, excluded: list[dict[str, Any]]) -> str:
    chars = list(raw)

    def repl(match: re.Match) -> str:
        start, end = match.span()
        region = raw[start:end]
        line, column = _line_column(raw, start)
        excluded.append({"kind": "comment", "reason": "HTML comment", "start": start,
                         "end": end, "line": line, "column": column})
        return re.sub(r"[^\r\n]", " ", region)

    return _COMMENT_RE.sub(repl, "".join(chars)) if False else _COMMENT_RE.sub(repl, raw)


def _mask_inline(line: str, excluded: list[dict[str, Any]], line_start: int, raw: str) -> str:
    chars = list(line)

    def record(kind: str, reason: str, start: int, end: int) -> None:
        abs_start = line_start + start
        abs_end = line_start + end
        if abs_end > abs_start:
            ln, col = _line_column(raw, abs_start)
            excluded.append({"kind": kind, "reason": reason, "start": abs_start,
                             "end": abs_end, "line": ln, "column": col})

    for match in _INLINE_CODE_RE.finditer(line):
        record("inline_code", "Inline code", match.start(), match.end())
        _mask_range(chars, match.start(), match.end())
    masked = "".join(chars)

    def replace_link(match: re.Match) -> str:
        text = match.group(1)
        target = match.group(2)
        text_rel = match.start(1) - match.start()
        record("link_target", "Link target", line_start + match.start(2), line_start + match.end(2))
        # Keep link text at its original column, blank the syntax around it.
        before = line[match.start():match.start(1)]
        after = line[match.end(1):match.end()]
        return " " * len(before) + text + " " * len(after)

    masked = _LINK_RE.sub(replace_link, masked)
    masked = _REF_LINK_RE.sub(lambda m: " " * (m.start(1) - m.start()) + m.group(1) + " " * (m.end() - m.end(1)), masked)
    for match in _AUTOLINK_RE.finditer(masked):
        record("url", "URL", line_start + match.start(), line_start + match.end())
        masked = masked[:match.start()] + " " * (match.end() - match.start()) + masked[match.end():]
    for match in _URL_RE.finditer(masked):
        record("url", "URL", line_start + match.start(), line_start + match.end())
        masked = masked[:match.start()] + " " * (match.end() - match.start()) + masked[match.end():]
    for match in _HTML_TAG_RE.finditer(masked):
        record("html_tag", "HTML tag", line_start + match.start(), line_start + match.end())
        masked = masked[:match.start()] + " " * (match.end() - match.start()) + masked[match.end():]
    # Emphasis markers are syntax; keep the enclosed text.
    masked = re.sub(r"\*+", lambda m: " " * len(m.group(0)), masked)
    masked = re.sub(r"(?<!\w)_{1,3}(?=\S)|(?<=\S)_{1,3}(?!\w)", lambda m: " " * len(m.group(0)), masked)
    return masked


def parse_document(raw: str) -> ParsedDocument:
    excluded: list[dict[str, Any]] = []
    work = _mask_comments(raw, excluded)
    raw_lines = raw.splitlines(keepends=True)
    work_lines = work.splitlines(keepends=True)
    if not raw_lines and raw == "":
        raw_lines, work_lines = [], []
    # Make sure a final unterminated line is represented identically.
    if len(raw_lines) != len(work_lines):
        raw_lines = raw.split("\n")
        work_lines = work.split("\n")
    lines: list[SourceLine] = []
    offset = 0
    for no, raw_line in enumerate(raw_lines, 1):
        raw_content = raw_line.rstrip("\r\n")
        work_content = work_lines[no - 1].rstrip("\r\n") if no - 1 < len(work_lines) else raw_content
        # A CRLF line ending has the same content length in raw and work.
        lines.append(SourceLine(no=no, raw=raw_content, start=offset, masked=work_content))
        offset += len(raw_line)

    # Front matter: only when the document starts with ---.
    first_index = 0
    while first_index < len(lines) and lines[first_index].raw.strip() == "":
        first_index += 1
    if first_index < len(lines) and lines[first_index].raw.lstrip("\ufeff").strip() == "---":
        close_index = None
        for j in range(first_index + 1, len(lines)):
            if lines[j].raw.strip() in ("---", "..."):
                close_index = j
                break
        if close_index is not None:
            start = lines[first_index].start
            last_line = lines[close_index]
            end = last_line.start + len(last_line.raw)
            # include trailing newline if present
            end = min(len(raw), end + 1)
            excluded.append({"kind": "frontmatter", "reason": "Front matter",
                             "start": start, "end": end,
                             "line": lines[first_index].no, "column": 1})
            for j in range(first_index, close_index + 1):
                lines[j].kind = "skip"
                lines[j].masked = " " * len(lines[j].masked)

    # Fenced and tiled code; tables; link definitions; heading/list markers.
    in_fence: tuple[str, int, int] | None = None  # char, length, line index
    for i, line in enumerate(lines):
        if line.kind == "skip":
            continue
        match = _FENCE_RE.match(line.masked)
        if in_fence is not None:
            if match and match.group(1)[0] == in_fence[0] and len(match.group(1)) >= in_fence[1] and not match.group(2).strip():
                start = lines[in_fence[2]].start
                end = line.start + len(line.raw)
                end = min(len(raw), end + 1)
                excluded.append({"kind": "fenced_code", "reason": "Fenced code block",
                                 "start": start, "end": end, "line": lines[in_fence[2]].no, "column": 1})
                for j in range(in_fence[2], i + 1):
                    lines[j].kind = "skip"
                    lines[j].masked = " " * len(lines[j].masked)
                in_fence = None
            else:
                line.kind = "skip"
                line.masked = " " * len(line.masked)
            continue
        if match:
            in_fence = (match.group(1)[0], len(match.group(1)), i)
            line.kind = "skip"
            line.masked = " " * len(line.masked)
            continue

    if in_fence is not None:
        start = lines[in_fence[2]].start
        excluded.append({"kind": "fenced_code", "reason": "Unclosed fenced code block",
                         "start": start, "end": len(raw), "line": lines[in_fence[2]].no, "column": 1})
        for j in range(in_fence[2], len(lines)):
            lines[j].kind = "skip"
            lines[j].masked = " " * len(lines[j].masked)

    # Table lines (the contract exempts tables as machine-necessary formatting).
    table_start = None
    table_last = None
    for i, line in enumerate(lines):
        if line.kind == "skip":
            continue
        stripped = line.masked.lstrip()
        if stripped.startswith("|") or (re.match(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$", line.masked)):
            line.kind = "skip"
            line.masked = " " * len(line.masked)
            if table_start is None:
                table_start = i
            table_last = i
        elif table_start is not None and stripped == "":
            # A table ends at a blank line.
            end_line = lines[table_last]
            excluded.append({"kind": "table", "reason": "Markdown table",
                             "start": lines[table_start].start,
                             "end": min(len(raw), end_line.start + len(end_line.raw) + 1),
                             "line": lines[table_start].no, "column": 1})
            table_start = None
            table_last = None
    if table_start is not None:
        end_line = lines[table_last]
        excluded.append({"kind": "table", "reason": "Markdown table",
                         "start": lines[table_start].start,
                         "end": min(len(raw), end_line.start + len(end_line.raw) + 1),
                         "line": lines[table_start].no, "column": 1})

    # Inline masking and block classification.
    headings: list[TextSpan] = []
    for i, line in enumerate(lines):
        if line.kind == "skip":
            continue
        if _HR_RE.match(line.masked) or _LINKDEF_RE.match(line.masked):
            kind = "link_definition" if _LINKDEF_RE.match(line.masked) else "separator"
            excluded.append({"kind": kind, "reason": "Markdown syntax",
                             "start": line.start, "end": line.start + len(line.raw),
                             "line": line.no, "column": 1})
            line.kind = "skip"
            line.masked = " " * len(line.masked)
            continue
        masked = _mask_inline(line.masked, excluded, line.start, raw)
        # Blockquote markers are syntax.
        bq = _BLOCKQUOTE_RE.match(masked)
        if bq:
            masked = " " * len(bq.group(1)) + masked[len(bq.group(1)):]
        if not masked.strip():
            line.kind = "skip"
            line.masked = masked
            continue
        atx = _ATX_RE.match(masked)
        if atx:
            text_start = atx.start(4)
            text_end = len(masked.rstrip())
            line.masked = " " * text_start + masked[text_start:text_end] + " " * (len(masked) - text_end)
            line.kind = "heading"
            headings.append(TextSpan(line.start + text_start, line.start + text_end, line.no,
                                     text_start + 1, line.masked[text_start:text_end].strip()))
            continue
        lst = _LIST_RE.match(masked)
        if lst:
            prefix = len(lst.group(1)) + len(lst.group(2)) + len(lst.group(3))
            line.masked = " " * prefix + masked[prefix:]
            line.kind = "list"
            continue
        line.kind = "prose"
        line.masked = masked

    # Setext headings: a nonblank prose line followed by an underline.
    for i in range(len(lines) - 1):
        if lines[i].kind != "prose":
            continue
        if _SETEXT_RE.match(lines[i + 1].masked):
            line = lines[i]
            text = line.masked
            lead = len(text) - len(text.lstrip())
            trail = len(text.rstrip())
            line.kind = "heading"
            line.masked = " " * lead + text[lead:trail] + " " * (len(text) - trail)
            headings.append(TextSpan(line.start + lead, line.start + trail, line.no,
                                     lead + 1, text[lead:trail].strip()))
            underline = lines[i + 1]
            underline.kind = "skip"
            excluded.append({"kind": "heading_underline", "reason": "Setext heading underline",
                             "start": underline.start, "end": underline.start + len(underline.raw),
                             "line": underline.no, "column": 1})
            underline.masked = " " * len(underline.masked)

    # Build blocks of consecutive prose or list lines (same kind).
    blocks: list[Block] = []
    current: list[SourceLine] = []
    current_kind = None

    def flush() -> None:
        nonlocal current, current_kind
        if not current:
            return
        text_parts: list[str] = []
        char_map: list[int] = []
        for idx, src in enumerate(current):
            if idx:
                text_parts.append("\n")
                # Map the synthetic newline to the original newline position.
                char_map.append(src.start - 1 if src.start > 0 else src.start)
            text_parts.append(src.masked)
            char_map.extend(range(src.start, src.start + len(src.masked)))
        blocks.append(Block(kind=current_kind or "prose", start_line=current[0].no,
                            text="".join(text_parts), char_map=char_map))
        current = []
        current_kind = None

    for line in lines:
        if line.kind in ("prose", "list"):
            if current and line.kind != current_kind:
                flush()
            if not current:
                current_kind = line.kind
            current.append(line)
        else:
            flush()
    flush()

    # Split sentences inside prose/list blocks.
    sentences: list[Sentence] = []
    for block in blocks:
        for start_idx, end_idx, text in split_sentence_ranges(block.text):
            if not text:
                continue
            if start_idx >= len(block.char_map):
                continue
            start_off = block.char_map[start_idx]
            last_idx = min(end_idx - 1, len(block.char_map) - 1)
            end_off = block.char_map[last_idx] + 1
            line, column = _line_column(raw, start_off)
            masked_text = mask_quotes(text)
            sentences.append(Sentence(text=text, masked=masked_text, block=block,
                                      block_start=start_idx, block_end=end_idx,
                                      start=start_off, end=end_off, line=line, column=column))

    return ParsedDocument(raw=raw, lines=lines, blocks=blocks, sentences=sentences,
                          headings=headings, excluded_regions=excluded)


def quote_spans(doc: ParsedDocument) -> list[QuoteSpan]:
    """Return complete double-quoted spans in parsed prose blocks.

    Offsets index ``doc.raw``. The curly and straight delimiters are kept
    separately so a caller can tell a wording change from a delimiter change.
    """
    spans: list[QuoteSpan] = []
    for block in doc.blocks:
        for match in _QUOTE_PAIR_RE.finditer(block.text):
            start = block.char_map[match.start()]
            end = block.char_map[match.end() - 1] + 1
            spans.append(
                QuoteSpan(
                    start=start,
                    end=end,
                    inner=match.group(0)[1:-1],
                    opening=block.text[match.start()],
                    closing=block.text[match.end() - 1],
                )
            )
    spans.sort(key=lambda span: span.start)
    return spans


_ABBREV = {
    "e.g", "i.e", "vs", "etc", "app", "no", "fig", "dr", "mr", "mrs", "ms",
    "jr", "sr", "st", "approx", "inc", "ltd", "cf", "al", "seq",
    "z. b", "b", "d. h", "h", "z", "d", "usw", "ggf", "evtl", "bzw",
    "vgl", "nr", "tel", "ca", "inkl", "exkl", "u", "a", "m", "n",
}


def split_sentence_ranges(block_text: str) -> list[tuple[int, int, str]]:
    """Split a block into (start, end, stripped text) with offsets preserved."""
    raw_bounds: list[tuple[int, int]] = []
    buf: list[str] = []
    i, n = 0, len(block_text)
    while i < n:
        ch = block_text[i]
        buf.append(ch)
        if ch in ".!?":
            j = i + 1
            while j < n and block_text[j] in ".!?":
                buf.append(block_text[j])
                j += 1
            k = j
            while k < n and block_text[k].isspace():
                k += 1
            if k == j:
                i = j - 1
            else:
                prev_word = "".join(buf).strip().split()[-1] if buf else ""
                if prev_word.endswith(".") and prev_word.lower().rstrip(".") in _ABBREV:
                    buf.extend(block_text[j:k])
                    i = k - 1
                else:
                    raw_bounds.append((i - len("".join(buf)) + 1, i + 1))
                    buf = []
                    i = k - 1
        i += 1
    tail = "".join(buf)
    if tail.strip():
        raw_bounds.append((n - len(tail), n))
    out: list[tuple[int, int, str]] = []
    for a, b in raw_bounds:
        while a < b and block_text[a].isspace():
            a += 1
        while b > a and block_text[b - 1].isspace():
            b -= 1
        if b > a:
            out.append((a, b, block_text[a:b]))
    return out


# ---------------------------------------------------------------------------
# Language detection (scripts and small stopword sets for supported languages)

NON_LATIN_SCRIPTS = {
    "cjk": re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]"),
    "cyrillic": re.compile(r"[\u0400-\u04ff]"),
    "arabic": re.compile(r"[\u0600-\u06ff]"),
    "devanagari": re.compile(r"[\u0900-\u097f]"),
    "hebrew": re.compile(r"[\u0590-\u05ff]"),
}
STOPWORDS = {
    "en": {"the", "and", "of", "to", "in", "is", "are", "for", "with", "that", "this", "you", "must", "shall", "before", "from", "can", "will", "not", "it", "a", "an", "be", "on", "as", "by"},
    "de": {"der", "die", "das", "und", "ist", "nicht", "ein", "eine", "mit", "für", "von", "zu", "den", "dem", "sich", "wird", "werden", "sie", "es", "auf", "auch", "als", "bei", "oder", "dass", "kann", "muss"},
    "fr": {"le", "la", "les", "des", "est", "une", "pour", "dans", "que", "qui", "sur", "avec", "ne", "pas", "du", "un", "et", "en", "ce", "sont", "vous", "nous"},
    "es": {"el", "la", "los", "las", "de", "que", "en", "un", "una", "por", "para", "con", "no", "se", "del", "es", "son", "como", "pero", "más"},
}


def detect_language(text: str) -> tuple[str, str]:
    """Return (language_code, script). Ambiguous short text returns (und, latin)."""
    for script, pattern in NON_LATIN_SCRIPTS.items():
        if len(pattern.findall(text)) >= 3:
            return script, script
    lower = re.findall(r"[a-zà-ÿ]+", text.lower())
    scores = {lang: sum(1 for w in lower if w in stopset) for lang, stopset in STOPWORDS.items()}
    best = max(scores, key=scores.get)
    if scores[best] == 0:
        # Explicit umlaut/ß signal for German prose.
        if re.search(r"[äöüß]", text.lower()):
            return "de", "latin"
        return "und", "latin"
    return best, "latin"


def is_supported_language(code: str) -> bool:
    return code in ("en", "de")


# ---------------------------------------------------------------------------
# Rule metadata and findings


def rule_catalog() -> dict[str, dict[str, dict[str, Any]]]:
    faa_source = "FAA Order 1000.36A; Writing User-Friendly Documents"
    iso_source = "ISO 24495-1:2023 working proxies"
    ste_source = "ASD-STE100 Issue 9 (structural categories)"
    din_source = "DIN 8581-1:2024 (working proxies)"
    catalog = {
        "faa-plain-language": {
            "WS-01a": {"title": "Average sentence length", "requirement": "Average sentence length at or below 20 words.", "deduction": "-5", "citation": "Order §6.a.4", "suggestion": "Split long sentences into shorter ones.", "category": "mechanical"},
            "WS-01b": {"title": "Overlong sentence", "requirement": "No sentence exceeds 35 words.", "deduction": "-2 each", "citation": "Order §6.a.4", "suggestion": "Break the sentence into shorter sentences.", "category": "mechanical"},
            "WS-01c": {"title": "Buried list", "requirement": "No sentence carries three or more semicolons.", "deduction": "-2 each", "citation": "Order §6.a.4, §6.d.4", "suggestion": "Turn the list into a vertical list.", "category": "mechanical"},
            "WS-02": {"title": "Long paragraph", "requirement": "No paragraph exceeds 150 words.", "deduction": "-2 each", "citation": "Order §6.a.5; Handbook §3.o", "suggestion": "Split the paragraph by topic.", "category": "mechanical"},
            "WS-03": {"title": "Passive voice", "requirement": "Passive voice stays at or below 10 percent of sentences.", "deduction": "-10 / -20", "citation": "Order §6.a.3; Handbook §3.e", "suggestion": "Name the actor and use active voice.", "category": "mechanical"},
            "WS-03b": {"title": "There is/are opener", "requirement": "Do not open a sentence with There is or There are.", "deduction": "-1 each", "citation": "Order §6.a.3", "suggestion": "Rewrite with a clear subject and verb.", "category": "mechanical"},
            "WS-04": {"title": "Shall", "requirement": "Use must, may, should, may not, or will instead of shall.", "deduction": "-5 each", "citation": "Order §6.a.7; Handbook §3.i", "suggestion": "Replace shall with the correct obligation word.", "category": "mechanical"},
            "WS-05": {"title": "Wordy phrase or jargon", "requirement": "Cut wordy phrases and legal jargon.", "deduction": "-2 each", "citation": "Order §6.d.1; Handbook App. A, B", "suggestion": "Use the direct plain word or phrase.", "category": "mechanical"},
            "WS-06": {"title": "Hidden verb", "requirement": "Write the verb directly (review, not carry out a review).", "deduction": "-2 each", "citation": "Order §6.d.2", "suggestion": "Replace the noun phrase with its verb.", "category": "mechanical"},
            "WS-07": {"title": "Filler qualifier", "requirement": "Remove filler qualifiers such as very or really.", "deduction": "-1 each", "citation": "Order §6.d.3", "suggestion": "Delete the filler or state the measurement.", "category": "mechanical"},
            "WS-08": {"title": "Unexplained acronym", "requirement": "Spell out an abbreviation at first use.", "deduction": "-3 / -1", "citation": "Order §6.a.6; Handbook §3.l", "suggestion": "Spell out the term with the acronym in parentheses, or write it out.", "category": "mechanical"},
            "WS-09": {"title": "Headings", "requirement": "A document over 600 words carries informative headings.", "deduction": "-10; -2 each", "citation": "Order §6.c; Handbook §3.m", "suggestion": "Add an informative heading or rename the generic heading.", "category": "mechanical"},
        },
        "iso-24495": {
            "ISO-R1": {"title": "Sentence length", "requirement": "Average at or below 20 words; no sentence over 40.", "deduction": "-5; -2 each", "citation": iso_source, "suggestion": "Shorten long sentences.", "category": "mechanical"},
            "ISO-R2": {"title": "Voice", "requirement": "Passive voice at or below 15 percent; no There is/are opener.", "deduction": "-10 / -20; -1", "citation": iso_source, "suggestion": "Use active voice and a concrete subject.", "category": "mechanical"},
            "ISO-R3": {"title": "Wordiness", "requirement": "No wordy phrase, legalism, Latinism, or hidden verb.", "deduction": "-2 each", "citation": iso_source, "suggestion": "Use the plain word or verb directly.", "category": "mechanical"},
            "ISO-R4": {"title": "Paragraph length", "requirement": "No prose paragraph over 150 words.", "deduction": "-2 each", "citation": iso_source, "suggestion": "Split the paragraph by topic.", "category": "mechanical"},
            "ISO-R5": {"title": "Headings", "requirement": "Documents over 400 words carry informative headings.", "deduction": "-10; -2 each", "citation": iso_source, "suggestion": "Add or rename the heading.", "category": "mechanical"},
            "ISO-R6": {"title": "Filler qualifier", "requirement": "Remove filler qualifiers.", "deduction": "-1 each", "citation": iso_source, "suggestion": "Delete the filler or give the measurement.", "category": "mechanical"},
            "ISO-R7": {"title": "Acronym discipline", "requirement": "Spell out abbreviations at first use.", "deduction": "-3 / -1", "citation": iso_source, "suggestion": "Define the acronym or write the term out.", "category": "mechanical"},
        },
        "asd-ste100": {
            "STE-01": {"title": "Sentence length", "requirement": "Average at or below 20 words; none over 25.", "deduction": "-5; -2 each", "citation": "ASD-STE100 Issue 9", "suggestion": "Split the sentence.", "category": "mechanical"},
            "STE-02": {"title": "Semicolon", "requirement": "Do not use semicolons.", "deduction": "-2 each", "citation": "ASD-STE100 Issue 9 Rule 8.1", "suggestion": "Split the sentence at the semicolon.", "category": "mechanical"},
            "STE-03": {"title": "Active voice", "requirement": "Use active voice and avoid There is/are openers.", "deduction": "-10; -1", "citation": "ASD-STE100 Issue 9 Section 3", "suggestion": "Name the actor and use active voice.", "category": "mechanical"},
            "STE-04": {"title": "Phrasal verb", "requirement": "Do not use phrasal verbs.", "deduction": "-2 each", "citation": "ASD-STE100 Issue 9 Rule 9.3", "suggestion": "Use the single plain verb.", "category": "mechanical"},
            "STE-05": {"title": "Nominalization", "requirement": "Use the verb, not a noun phrase.", "deduction": "-2 each", "citation": "ASD-STE100 Issue 9 Rule 3.7 direction", "suggestion": "Replace the noun phrase with the verb.", "category": "mechanical"},
            "STE-06": {"title": "Vague quality claim", "requirement": "Avoid vague quality-claim adjectives.", "deduction": "-2 each", "citation": "ASD-STE100 dictionary principle", "suggestion": "State the measurement or delete the claim.", "category": "mechanical"},
            "STE-07": {"title": "Paragraph discipline", "requirement": "One topic per paragraph; at most six sentences.", "deduction": "-2 each", "citation": "ASD-STE100 Issue 9 Section 6", "suggestion": "Split the paragraph or use a numbered list.", "category": "mechanical"},
        },
        "din-8581": {
            "DIN-R1": {"title": "Satzlänge", "requirement": "Kein Satz über 25 Wörter; Durchschnitt höchstens 15.", "deduction": "-2 each; -5", "citation": "DIN 8581-1 Kl. 6.1", "suggestion": "Teilen Sie den Satz.", "category": "mechanical"},
            "DIN-R2": {"title": "Satzstruktur", "requirement": "Ein Satz, ein Gedanke; kein Semikolon.", "deduction": "-2 each", "citation": "DIN 8581-1 Kl. 6.2", "suggestion": "Teilen Sie den Satz am Semikolon.", "category": "mechanical"},
            "DIN-R3": {"title": "Verneinungen", "requirement": "Höchstens eine Verneinung pro Satz.", "deduction": "-1 each", "citation": "DIN 8581-1 Satzebene", "suggestion": "Formulieren Sie positiv.", "category": "mechanical"},
            "DIN-R4": {"title": "Passiv", "requirement": "Aktiv statt Passiv; kein Es wird-Einstieg.", "deduction": "-10 / -20; -1", "citation": "DIN 8581-1 Satzebene", "suggestion": "Nennen Sie die handelnde Person.", "category": "mechanical"},
            "DIN-R5": {"title": "Würde-Umschreibung", "requirement": "Keine würde-Umschreibung; nutzen Sie das Hauptverb.", "deduction": "-1 each", "citation": "DIN 8581-1 Satzebene", "suggestion": "Schreiben Sie das Hauptverb.", "category": "mechanical"},
            "DIN-R6": {"title": "Abkürzungen", "requirement": "Abkürzungen ausschreiben.", "deduction": "-2 each", "citation": "DIN 8581-1 Wortebene", "suggestion": "Schreiben Sie die Abkürzung aus.", "category": "mechanical"},
            "DIN-R7": {"title": "Zahlen", "requirement": "Zahlen zwei bis zwölf als Ziffern schreiben.", "deduction": "-1 each", "citation": "DIN 8581-1 Wortebene", "suggestion": "Schreiben Sie die Zahl als Ziffer.", "category": "mechanical"},
            "DIN-R8": {"title": "Bekannte Wörter", "requirement": "Keine versteckten Verben oder unnötigen Fremdwörter.", "deduction": "-2 each", "citation": "DIN 8581-1 Kl. 7.1.2", "suggestion": "Nutzen Sie das bekannte Wort oder Verb.", "category": "mechanical"},
            "DIN-R9": {"title": "Textstruktur", "requirement": "Kurze Absätze und informative Überschriften.", "deduction": "-2 each; -10", "citation": "DIN 8581-1 Textebene", "suggestion": "Teilen Sie den Text und nutzen Sie eine informative Überschrift.", "category": "mechanical"},
        },
    }
    for bundle_id, entries in RULE_EXAMPLES.items():
        for rule_id, examples in entries.items():
            catalog[bundle_id][rule_id]["examples"] = examples
    return catalog


def validate_rule_catalog_examples(catalog: dict[str, dict[str, dict[str, Any]]]) -> list[str]:
    """Return rule identifiers whose required example data is missing or invalid."""
    invalid: list[str] = []
    for rule_id, metadata in catalog.items():
        examples = metadata.get("examples")
        if not isinstance(examples, dict):
            invalid.append(rule_id)
            continue
        if not all(
            isinstance(examples.get(key), str) and examples.get(key, "").strip()
            for key in ("violation", "fix")
        ):
            invalid.append(rule_id)
            continue
        if "keep" in examples and not (
            isinstance(examples.get("keep"), str) and examples.get("keep", "").strip()
        ):
            invalid.append(rule_id)
    return invalid


# Bundle rule constants ported from the shipped deterministic scorers.

FAA_ABBREV = _ABBREV
FAA_WHITELIST = {
    "WS", "FAA", "MCP", "LLM", "KB", "CI", "PR",
    "AI", "YAML", "JSON", "HTTP", "HTTPS", "URL", "URI", "API", "SSH", "TLS",
    "DNS", "TCP", "UDP", "IP", "MAC", "VLAN", "VPN", "OIDC", "SSO", "RBAC",
    "CVE", "SQL", "UTC", "RFC", "WAF", "CDN", "GPU", "CPU", "RAM", "SSD",
    "PVC", "PV", "CRD", "PID", "CLI", "PDF", "SLO", "SLA", "TTS", "UI",
    "UX", "QA", "README", "TODO", "J", "TTL", "LAN", "JS", "GUI", "GC",
    "CDP", "CSS", "DB", "OS", "HTML", "IPC", "ESM",
    "CIDR", "SNAT", "VIP", "PPID", "JSONL", "REPL",
    "RPC", "NXDOMAIN", "NODATA", "NOPASSWD", "RIFF", "ISO", "DIN", "POSIX",
    "ASD", "STE100",
}
FAA_COMMON_WORDS = {
    "must", "not", "true", "false", "open", "fixed", "existing", "chosen",
    "transient", "workflow", "plugin", "shipped", "blocked", "ok", "pass",
    "fail", "old", "new", "pre", "listen", "shall", "should", "may", "when",
    "then",
}
ISO_ACRO_WHITELIST = {
    "HTTP", "HTTPS", "URL", "URI", "API", "JSON", "XML", "CSV", "PDF",
    "ID", "OK", "AI", "UI", "UX", "IP", "DNS", "SQL",
}
ROMAN = {"II", "III", "IV", "VI", "VII", "VIII", "IX", "XI", "XII"}
ACRO_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,7}s?\b")
DOMAIN_IDENTIFIER_RE = re.compile(
    r"\b(?:ATT&CK|T\d{4}(?:\.\d{3})?|CVE-\d{4}-\d{4,}|CWE-\d+|"
    r"CVSS(?::\d+(?:\.\d+)?)?|TLP:[A-Z]+)\b"
)
ABBREV = _ABBREV
IRREGULAR_PARTICIPLES = {
    "done", "made", "given", "taken", "seen", "known", "written", "shown",
    "held", "kept", "sent", "set", "put", "run", "begun", "chosen", "driven",
    "eaten", "fallen", "forgotten", "gotten", "hidden", "broken", "spoken",
    "stolen", "thrown", "worn", "built", "bought", "brought", "caught",
    "taught", "thought", "found", "felt", "dealt", "meant", "met", "paid",
    "said", "told", "sold", "spent", "left", "lost", "read", "led", "won",
    "gone", "come", "become", "born", "sworn", "torn", "drawn", "withdrawn",
    "grown", "blown", "flown", "sewn", "mistaken", "proven", "sung", "sunk",
    "drunk", "struck", "stuck", "understood", "undergone", "overcome",
    "forsaken", "shaken", "cut", "hit", "let", "shut",
}
PASSIVE_RE = re.compile(
    r"\b(am|is|are|was|were|be|been|being)\b(?:\s+not)?(?:\s+\w+ly)?\s+"
    r"(\w+ed|" + "|".join(sorted(IRREGULAR_PARTICIPLES)) + r")\b", re.I)
THERE_RE = re.compile(r"^\s*there\s+(is|are|was|were)\b", re.I)
HIDDEN_VERB_RE = re.compile(
    r"\b(carry(?:ing)? out|conducts?|conducted|performs?|performed|makes?|made|"
    r"undertakes?|undertook|provides?|provided)\s+(an?\s+)?"
    r"(reviews?|assessments?|calculations?|determinations?|evaluations?|"
    r"examinations?|analyses|analysis|verifications?|validations?|"
    r"inspections?|investigations?|monitoring|implementations?|"
    r"considerations?|revisions?|corrections?|measurements?|audits?|testing|"
    r"checks?|comparisons?|translations?|enumerations?|dispositions?|"
    r"designations?|certifications?)\b", re.I)
FAA_WORDY = [
    "in order to", "in order that", "prior to", "subsequent to",
    "in the event that", "due to the fact that", "at the present time",
    "at a later date", "for the purpose of", "as a means of",
    "as prescribed by", "in accordance with", "pertaining to", "so as to",
    "such that", "in the process of", "in the near future", "in view of",
    "in view of the above", "with respect to", "with reference to",
    "with the exception of", "in regard to", "in lieu of",
    "until such time as", "under the provisions of", "is required to",
    "are required to", "is authorized to", "is responsible for",
    "has a requirement for", "incumbent upon", "it is essential",
    "it is requested", "it appears", "be advised", "addressees are requested",
    "take action", "make modifications", "successfully complete",
    "close proximity", "a number of", "the month of", "the use of",
    "time period", "point in time", "in a timely manner", "no later than",
    "not later than", "state-of-the-art", "inter alia",
    "is in consonance with", "provided that", "set forth in",
    "the undersigned", "this office", "your office", "and/or", "utilize",
    "utilization", "facilitate", "commence", "initiate", "ascertain",
    "endeavor", "disseminate", "furnish", "procure", "promulgate",
    "promulgated", "pursuant", "aforementioned", "aforesaid", "heretofore",
    "hereby", "herein", "hereinafter", "therein", "thereof", "therewith",
    "thereunto", "whereas", "witnesseth", "whosoever", "whatsoever",
    "whensoever", "thenceforth", "henceforward", "henceforth", "unto",
    "abeyance", "accorded", "addressees", "herewith", "afore-granted",
    "before-mentioned", "under-mentioned", "within-named", "to wit",
    "obligate", "necessitate", "expedite", "expeditious",
]
ISO_WORDY = [
    "in order to", "in order that", "prior to", "subsequent to",
    "in the event that", "due to the fact that", "at the present time",
    "at a later date", "for the purpose of", "as a means of",
    "in accordance with", "pertaining to", "so as to", "with respect to",
    "with reference to", "with the exception of", "in regard to",
    "in lieu of", "until such time as", "a number of", "the use of",
    "time period", "point in time", "in a timely manner", "close proximity",
    "it is important to note that", "it should be noted that", "please be advised",
    "take action", "make modifications", "successfully complete", "and/or",
    "utilize", "utilization", "facilitate", "commence", "initiate",
    "ascertain", "endeavor", "disseminate", "furnish", "procure", "pursuant",
    "aforementioned", "aforesaid", "heretofore", "hereby", "herein",
    "hereinafter", "therein", "thereof", "whereas", "witnesseth",
    "necessitate", "expedite", "expeditious", "state-of-the-art",
]


def _compile_wordy(phrases: list[str]) -> list[tuple[str, re.Pattern]]:
    patterns = [(p, re.compile(r"\b" + r"\s+".join(re.escape(w) for w in p.split()) + r"\b", re.I))
                for p in phrases]
    patterns.append(("on a <x> basis", re.compile(r"\bon a \w+ basis\b", re.I)))
    return patterns


FAA_WORDY_PATTERNS = _compile_wordy(FAA_WORDY)
ISO_WORDY_PATTERNS = _compile_wordy(ISO_WORDY)
FAA_QUALIFIERS = re.compile(
    r"\b(very|really|totally|completely|definitely|extremely|absolutely|utterly)\b", re.I)
ISO_QUALIFIERS = re.compile(
    r"\b(very|really|totally|completely|definitely|extremely|absolutely|utterly|"
    r"quite|rather|somewhat|basically|actually|literally)\b", re.I)
STE_PHRASAL = [
    "carry out", "carried out", "carries out", "carrying out", "carry on",
    "carried on", "carry on with", "spin up", "spun up", "spin down",
    "tear down", "tore down", "take off", "takes off", "took off", "put off",
    "puts off", "set up", "sets up", "set up for", "give up", "gives up",
    "gave up", "turn on", "turn off", "turns on", "turns off", "turn on to",
    "look at", "looks at", "looked at", "look into", "look for", "go through",
    "goes through", "went through", "bring in", "brings in", "point out",
    "points out", "pointed out", "find out", "finds out", "found out",
    "work out", "works out", "worked out", "check out", "checks out",
    "clean up", "cleans up", "fill in", "fills in", "fill out", "fills out",
    "hook up", "hooks up", "knock out", "knocks out", "print out",
    "prints out", "show up", "shows up", "sort out", "sorts out",
    "throw away", "throws away", "tie in", "ties in", "trade off", "trades off",
    "make up", "makes up", "made up", "break down", "breaks down", "broke down",
    "bring up", "brings up", "brought up", "call out", "calls out",
    "call up", "shut down", "shuts down", "start up", "starts up", "warm up",
    "warms up", "wipe out", "wipes out", "hook into", "dial in",
]
STE_PHRASAL_RE = re.compile(r"\b(" + "|".join(re.escape(v) for v in STE_PHRASAL) + r")\b", re.I)
STE_VAGUE_RE = re.compile(
    r"\b(seamless|seamlessly|robust|robustness|powerful|powerfully|cutting-edge|"
    r"effortless|effortlessly|blazing(?:-fast)?|game-changing|best-in-class|"
    r"state-of-the-art|revolutionary|world-class|industry-leading|"
    r"next-generation|innovative|intuitive|stunning|amazing|awesome|fantastic|"
    r"incredible|magical|elite|premier|superior)\b", re.I)
DIN_ABBREV = _ABBREV
DIN_ABBREV_DE = [
    ("z. B.", "zum Beispiel"), ("z.B.", "zum Beispiel"), ("d. h.", "das heißt"),
    ("d.h.", "das heißt"), ("usw.", "und so weiter"), ("ggf.", "gegebenenfalls"),
    ("evtl.", "eventuell"), ("bzw.", "beziehungsweise"), ("u. a.", "unter anderem"),
    ("insb.", "insbesondere"), ("vgl.", "vergleiche"), ("ca.", "etwa"),
]


def _din_phrase_re(p: str) -> re.Pattern:
    body = r"\s+".join(re.escape(w) for w in p.split())
    tail = r"\b" if p[-1].isalnum() else ""
    return re.compile(r"\b" + body + tail, re.I)


DIN_ABBREV_RE = [(_din_phrase_re(p), res) for p, res in DIN_ABBREV_DE]
DIN_NUMBER_WORD_RE = re.compile(
    r"\b(zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|elf|zwölf)\b", re.I)
DIN_HIDDEN = [
    (r"eine\s+Entscheidung\s+treffen|eine\s+Entscheidung\s+trifft", "entscheiden"),
    (r"eine\s+Prüfung\s+(?:durchführen|durchgeführt)", "prüfen"),
    (r"eine\s+Überprüfung\s+(?:durchführen|durchgeführt)", "prüfen"),
    (r"eine\s+Untersuchung\s+(?:durchführen|durchgeführt)", "untersuchen"),
    (r"zur\s+Verfügung\s+(?:stellen|stellt|stellte|gestellt)", "bereitstellen"),
    (r"in\s+Anspruch\s+(?:nehmen|nimmt|nahm|genommen)", "nutzen"),
    (r"zur\s+Anwendung\s+(?:bringen|bringt|brachte|gebracht|kommen|kommt|kam)", "anwenden"),
    (r"zum\s+Einsatz\s+(?:kommen|kommt|kam)", "genutzt werden"),
    (r"in\s+Erfahrung\s+(?:bringen|bringt|brachte|gebracht)", "herausfinden"),
    (r"in\s+Verbindung\s+(?:setzen|setzt|gesetzt)", "kontaktieren"),
    (r"in\s+Verbindung\s+mit", "mit"), (r"im\s+Hinblick\s+auf", "für"),
    (r"im\s+Zuge\s+von", "bei"), (r"im\s+Rahmen\s+von", "bei"),
    (r"aufgrund\s+von", "wegen"), (r"zu\s+einem\s+späteren\s+Zeitpunkt", "später"),
    (r"zum\s+jetzigen\s+Zeitpunkt", "jetzt"),
    (r"zum\s+gegenwärtigen\s+Zeitpunkt", "jetzt"),
    (r"in\s+der\s+Lage\s+(?:sein|ist|sind|war|waren)", "können"),
    (r"die\s+Möglichkeit\s+(?:haben|hat|hatte)", "können"),
]
DIN_HIDDEN_RES = [(re.compile(r"\b" + p + r"\b", re.I), res) for p, res in DIN_HIDDEN]
DIN_FOREIGN_RE = re.compile(
    r"\b(Applikationen?|implementieren|Implementierungen?|modifizieren|"
    r"Modifikationen?|utilisieren|Utilisierung)\b", re.I)
DIN_IRREGULAR_PARTICIPLES = {
    "gemacht", "gegeben", "genommen", "gesehen", "geschrieben", "gesagt",
    "gefunden", "geworden", "gebracht", "gedacht", "gelesen", "geschickt",
    "gesendet", "gewesen", "gehabt", "getan", "gestanden", "geblieben",
    "geschlossen", "gewachsen", "verloren", "gelassen", "vorgenommen",
}
DIN_AUX_RE = re.compile(r"\b(wird|werden|wurde|wurden)\b", re.I)
DIN_PARTICIPLE_RE = re.compile(
    r"\b((?:ge|be|ver|er|ent|emp|zer)\w+(?:t|en)|\w+iert|\w*ge\w\w+(?:t|en)|"
    + "|".join(sorted(DIN_IRREGULAR_PARTICIPLES)) + r")\b", re.I)
DIN_ES_WIRD_RE = re.compile(r"^\s*es\s+(wird|werden)\b", re.I)
DIN_WUERDE_RE = re.compile(r"\bwürde[nsdt]?\b", re.I)
DIN_NEGATION_RE = re.compile(
    r"\b(nicht|kein|keine|keinen|keinem|keiner|keines|nichts|nie|ohne|niemand\w*)\b", re.I)
DIN_GENERIC_HEADINGS = {
    "allgemeines", "übersicht", "einleitung", "verschiedenes", "sonstiges",
    "inhalt", "inhalte", "hintergrund", "details", "hinweise", "informationen",
    "zweck", "schluss", "bemerkungen", "anmerkungen", "weiteres",
}
STE_GENERIC = GENERIC_HEADINGS
ISO_GENERIC = GENERIC_HEADINGS


@dataclass
class EngineConfig:
    bundle_id: str
    version: str
    language: str = "en"
    bar: int = 80
    exempt_below_words: int = 50
    acronym_whitelist: frozenset[str] = field(default_factory=frozenset)
    domain_identifiers: bool = False
    passive_ratio_thresholds: tuple[float, float] = (0.10, 0.25)


class ScoringEngine:
    def __init__(self, raw: str, config: EngineConfig):
        self.raw = raw
        self.config = config
        self.doc = parse_document(raw)
        self.findings: list[dict[str, Any]] = []
        self.catalog = rule_catalog().get(config.bundle_id, {})
        self.sentences = self.doc.sentences
        self.prose_blocks = [b for b in self.doc.blocks if b.kind == "prose"]
        self.language = config.language

    def word_list(self, text: str) -> list[str]:
        return words(text, self.language)

    def add(self, rule: str, deduction: int, start: int, end: int, message: str, suggestion: str | None = None) -> None:
        start = max(0, min(start, len(self.raw)))
        end = max(start, min(end, len(self.raw)))
        if end <= start:
            # Point at the nearest non-empty source region.
            end = min(len(self.raw), start + 1)
        if end <= start:
            evidence = ""
        else:
            evidence = self.raw[start:end]
        line, column = _line_column(self.raw, start)
        meta = self.catalog.get(rule, {})
        if deduction >= 5:
            severity = "high"
        elif deduction >= 2:
            severity = "medium"
        elif deduction > 0:
            severity = "low"
        else:
            severity = "info"
        self.findings.append({
            "rule": rule,
            "deduction": deduction,
            "line": line,
            "column": column,
            "start": start,
            "end": end,
            "evidence": evidence,
            "message": message,
            "title": meta.get("title", rule),
            "severity": severity,
            "citation": meta.get("citation", ""),
            "suggestion": suggestion or meta.get("suggestion", ""),
        })

    def add_sentence(self, rule: str, deduction: int, sentence: Sentence, message: str,
                     suggestion: str | None = None, local_start: int = 0,
                     local_end: int | None = None) -> None:
        if local_end is None:
            local_start, local_end = 0, len(sentence.text)
            start, end = sentence.span()
        else:
            start, end = sentence.raw_span_for(local_start, local_end)
        self.add(rule, deduction, start, end, message, suggestion)

    def add_block(self, rule: str, deduction: int, block: Block, message: str,
                  suggestion: str | None = None) -> None:
        if block.char_map:
            start = block.char_map[0]
            end = block.char_map[-1] + 1
        else:
            start = end = 0
        self.add(rule, deduction, start, end, message, suggestion)

    def add_heading(self, rule: str, deduction: int, heading: TextSpan, message: str,
                    suggestion: str | None = None) -> None:
        self.add(rule, deduction, heading.start, heading.end, message, suggestion)

    def _doc_words(self) -> int:
        return sum(len(self.word_list(line.masked)) for line in self.doc.lines
                   if line.kind in ("prose", "list"))

    def _acronym_findings(self, rule: str, whitelist: set[str], qualifiers_masked: bool,
                          common_words: set[str] | None = None,
                          compound: bool = False, posix: bool = False) -> None:
        if not self.sentences:
            return
        global_parts: list[str] = []
        spans: list[tuple[int, int, Sentence]] = []
        cursor = 0
        for sentence in self.sentences:
            masked = sentence.masked if qualifiers_masked else sentence.text
            if self.config.domain_identifiers:
                masked = DOMAIN_IDENTIFIER_RE.sub(lambda match: " " * len(match.group(0)), masked)
            if global_parts:
                global_parts.append(" ")
                cursor += 1
            start_global = cursor
            global_parts.append(masked)
            spans.append((start_global, start_global + len(masked), sentence))
            cursor += len(masked)
        prose_all = "".join(global_parts)
        lower_words = set(re.findall(r"[a-z]+", prose_all))
        counts: dict[str, int] = {}
        first_pos: dict[str, int] = {}
        compounds: dict[str, int] = {}
        for match in ACRO_RE.finditer(prose_all):
            acro = match.group(0)
            counts[acro] = counts.get(acro, 0) + 1
            first_pos.setdefault(acro, match.start())
            if compound:
                prev = prose_all[match.start() - 1] if match.start() > 0 else ""
                nxt = prose_all[match.end()] if match.end() < len(prose_all) else ""
                if prev == "-" or nxt == "-":
                    compounds[acro] = compounds.get(acro, 0) + 1

        def locate(pos: int) -> tuple[int, int]:
            for gstart, gend, sentence in spans:
                if gstart <= pos < gend:
                    local = pos - gstart
                    return sentence.raw_span_for(local, local + 1)
            return (0, 0)

        for acro, count in sorted(counts.items()):
            if acro in whitelist or acro in ROMAN:
                continue
            if acro.endswith("s") and acro[:-1] in whitelist:
                continue
            if re.fullmatch(r"[A-Z]\d", acro):
                continue
            base = re.match(r"[A-Z]+", acro).group(0)
            if base in whitelist:
                continue
            if acro.lower() in lower_words or (common_words and acro.lower() in common_words):
                continue
            if compound and compounds.get(acro) == count:
                continue
            if posix and (re.fullmatch(r"SIG[A-Z]{2,}", acro) or re.fullmatch(r"E[A-Z]{4,}", acro)):
                continue
            pos = first_pos[acro]
            start, end = locate(pos)
            # Include the whole acronym in the span.
            if end > start:
                end = start + len(acro)
            defined = f"({acro})" in prose_all
            if defined:
                def_pos = prose_all.find(f"({acro})")
                if pos < def_pos:
                    self.add(rule, 3, start, end,
                             f"'{acro}' used before its spelled-out first use")
                    continue
                continue
            if count == 1:
                self.add(rule, 1, start, end,
                         f"'{acro}' introduced for a one-time term; write it out")
            else:
                self.add(rule, 3, start, end,
                         f"'{acro}' used {count}x with no spelled-out first use '({acro})'")

    def finalize(self) -> dict[str, Any]:
        doc_words = self._doc_words()
        exempt = not self.sentences or doc_words < self.config.exempt_below_words
        excluded = self.doc.excluded_regions
        if exempt:
            if not self.sentences:
                reason = "no_prose"
            else:
                reason = f"fewer than {self.config.exempt_below_words} prose words"
            return {
                "version": self.config.version,
                "score": None,
                "band": "exempt",
                "exempt": True,
                "exempt_reason": reason,
                "doc_words": doc_words,
                "avg_sentence_words": None,
                "findings": [],
                "excluded_regions": excluded,
            }
        per_rule: dict[str, int] = {}
        for finding in self.findings:
            if finding["deduction"]:
                per_rule[finding["rule"]] = per_rule.get(finding["rule"], 0) + finding["deduction"]
        capped = {rule: min(value, 30) for rule, value in per_rule.items()}
        score = max(0, 100 - sum(capped.values()))
        # Self-check the contract that every source span points into the input.
        for finding in self.findings:
            if finding["start"] < 0 or finding["end"] > len(self.raw) or finding["end"] < finding["start"]:
                raise RuntimeError(f"invalid finding span: {finding['rule']}")
            finding["evidence"] = self.raw[finding["start"]:finding["end"]]
        self.findings.sort(key=lambda item: (item["start"], item["rule"], item["end"]))
        return {
            "version": self.config.version,
            "score": score,
            "band": band_for(score, self.config.bar),
            "exempt": False,
            "exempt_reason": None,
            "doc_words": doc_words,
            "avg_sentence_words": round(sum(len(self.word_list(s.text)) for s in self.sentences) / len(self.sentences), 1),
            "findings": self.findings,
            "excluded_regions": excluded,
        }

    # ------------------------------------------------------------------
    # Bundle rules

    def score(self) -> dict[str, Any]:
        if not self.sentences or self._doc_words() < self.config.exempt_below_words:
            return self.finalize()
        bundle = self.config.bundle_id
        if bundle == "faa-plain-language":
            self._score_faa()
        elif bundle == "iso-24495":
            self._score_iso()
        elif bundle == "asd-ste100":
            self._score_ste()
        elif bundle == "din-8581":
            self._score_din()
        else:
            raise ValueError(f"unknown ruleset bundle: {bundle}")
        return self.finalize()

    def _score_faa(self) -> None:
        sents = self.sentences
        lens = [len(self.word_list(s.text)) for s in sents]
        avg = sum(lens) / len(lens) if lens else 0
        if avg > 20:
            self.add_sentence("WS-01a", 5, sents[0], f"average sentence length {avg:.1f} words (limit 20)")
        for sentence, n in zip(sents, lens):
            if n > 35:
                self.add_sentence("WS-01b", 2, sentence, f"sentence of {n} words")
            if sentence.text.count(";") >= 3:
                self.add_sentence("WS-01c", 2, sentence,
                                  f"buried list ({sentence.text.count(';')} semicolons)")
        for block in self.prose_blocks:
            count = len(self.word_list(block.text))
            if count > 150:
                self.add_block("WS-02", 2, block, f"paragraph of {count} words (limit 150)")
        passive = 0
        for sentence in sents:
            if THERE_RE.match(sentence.text):
                self.add_sentence("WS-03b", 1, sentence, "'There is/are' opener")
            if PASSIVE_RE.search(sentence.text):
                passive += 1
                self.add_sentence("WS-03", 0, sentence, "passive candidate")
        ratio = passive / len(sents)
        lower, upper = self.config.passive_ratio_thresholds
        if ratio > upper:
            self.add_sentence("WS-03", 20, sents[0], f"passive ratio {ratio:.0%} over {upper:.0%}")
        elif ratio > lower:
            self.add_sentence("WS-03", 10, sents[0], f"passive ratio {ratio:.0%} over {lower:.0%}")
        for sentence in sents:
            shall_hits = [m for m in re.finditer(r"\bshall\b", sentence.text, re.I)
                          if m.group(0) != "SHALL"]
            if shall_hits:
                first = shall_hits[0]
                self.add_sentence("WS-04", 5, sentence, "'shall'",
                                  local_start=first.start(), local_end=first.end())
        for sentence in sents:
            for _name, pattern in FAA_WORDY_PATTERNS:
                for match in pattern.finditer(sentence.text):
                    self.add_sentence("WS-05", 2, sentence,
                                      f"'{match.group(0)}' -> use the plain form",
                                      local_start=match.start(), local_end=match.end())
            for match in HIDDEN_VERB_RE.finditer(sentence.text):
                self.add_sentence("WS-06", 2, sentence, f"hidden verb '{match.group(0)}'",
                                  local_start=match.start(), local_end=match.end())
        for sentence in sents:
            masked = sentence.masked
            for match in FAA_QUALIFIERS.finditer(masked):
                self.add_sentence("WS-07", 1, sentence, f"filler qualifier '{match.group(0)}'",
                                  local_start=match.start(), local_end=match.end())
        self._acronym_findings("WS-08", FAA_WHITELIST | set(self.config.acronym_whitelist), qualifiers_masked=True,
                               common_words=FAA_COMMON_WORDS, compound=True, posix=True)
        doc_words = self._doc_words()
        if doc_words > 600 and not self.doc.headings:
            first = sents[0] if sents else None
            if first:
                self.add_sentence("WS-09", 10, first, f"{doc_words} words with no headings")
        for heading in self.doc.headings:
            core = re.sub(r"[^A-Za-z ]", "", heading.text).strip().lower()
            if core in FAA_GENERIC_HEADINGS:
                self.add_heading("WS-09", 2, heading, f"generic heading '{heading.text}'")

    def _score_iso(self) -> None:
        sents = self.sentences
        lens = [len(self.word_list(s.text)) for s in sents]
        avg = sum(lens) / len(lens) if lens else 0
        if avg > 20:
            self.add_sentence("ISO-R1", 5, sents[0], f"average sentence length {avg:.1f} words (limit 20)")
        for sentence, n in zip(sents, lens):
            if n > 40:
                self.add_sentence("ISO-R1", 2, sentence, f"sentence of {n} words")
        passive = 0
        for sentence in sents:
            if THERE_RE.match(sentence.text):
                self.add_sentence("ISO-R2", 1, sentence, "'There is/are' opener")
            if PASSIVE_RE.search(sentence.text):
                passive += 1
                self.add_sentence("ISO-R2", 0, sentence, "passive candidate")
        ratio = passive / len(sents)
        if ratio > 0.25:
            self.add_sentence("ISO-R2", 20, sents[0], f"passive ratio {ratio:.0%} over 25%")
        elif ratio > 0.15:
            self.add_sentence("ISO-R2", 10, sents[0], f"passive ratio {ratio:.0%} over 15%")
        for sentence in sents:
            for _name, pattern in ISO_WORDY_PATTERNS:
                for match in pattern.finditer(sentence.text):
                    self.add_sentence("ISO-R3", 2, sentence,
                                      f"'{match.group(0)}' -> use the plain form",
                                      local_start=match.start(), local_end=match.end())
            for match in HIDDEN_VERB_RE.finditer(sentence.text):
                self.add_sentence("ISO-R3", 2, sentence, f"hidden verb '{match.group(0)}'",
                                  local_start=match.start(), local_end=match.end())
        for block in self.prose_blocks:
            count = len(self.word_list(block.text))
            if count > 150:
                self.add_block("ISO-R4", 2, block, f"paragraph of {count} words (limit 150)")
        doc_words = self._doc_words()
        if doc_words > 400 and not self.doc.headings:
            self.add_sentence("ISO-R5", 10, sents[0], f"{doc_words} words with no headings")
        for heading in self.doc.headings:
            core = re.sub(r"[^A-Za-z ]", "", heading.text).strip().lower()
            if core in ISO_GENERIC:
                self.add_heading("ISO-R5", 2, heading, f"generic heading '{heading.text}'")
        for sentence in sents:
            for match in ISO_QUALIFIERS.finditer(sentence.text):
                self.add_sentence("ISO-R6", 1, sentence, f"filler qualifier '{match.group(0)}'",
                                  local_start=match.start(), local_end=match.end())
        self._acronym_findings("ISO-R7", ISO_ACRO_WHITELIST, qualifiers_masked=False)

    def _score_ste(self) -> None:
        sents = self.sentences
        lens = [len(self.word_list(s.text)) for s in sents]
        avg = sum(lens) / len(lens) if lens else 0
        if avg > 20:
            self.add_sentence("STE-01", 5, sents[0], f"average sentence length {avg:.1f} words (limit 20)")
        for sentence, n in zip(sents, lens):
            if n > 25:
                self.add_sentence("STE-01", 2, sentence, f"sentence of {n} words (limit 25)")
        for sentence in sents:
            n_semi = sentence.text.count(";")
            if n_semi:
                self.add_sentence("STE-02", 2 * n_semi, sentence,
                                  f"semicolon x{n_semi} (banned; split into sentences)")
        passive = 0
        for sentence in sents:
            if THERE_RE.match(sentence.text):
                self.add_sentence("STE-03", 1, sentence, "'There is/are' opener (actor missing)")
            if PASSIVE_RE.search(sentence.text):
                passive += 1
                self.add_sentence("STE-03", 0, sentence, "passive candidate")
        ratio = passive / len(sents)
        if ratio > 0.10:
            self.add_sentence("STE-03", 10, sents[0], f"passive ratio {ratio:.0%} over 10%")
        for sentence in sents:
            for match in STE_PHRASAL_RE.finditer(sentence.text):
                self.add_sentence("STE-04", 2, sentence,
                                  f"phrasal verb '{match.group(0)}' -> use the single plain verb",
                                  local_start=match.start(), local_end=match.end())
            for match in HIDDEN_VERB_RE.finditer(sentence.text):
                self.add_sentence("STE-05", 2, sentence, f"nominalization '{match.group(0)}'",
                                  local_start=match.start(), local_end=match.end())
            for match in STE_VAGUE_RE.finditer(sentence.text):
                self.add_sentence("STE-06", 2, sentence,
                                  f"vague adjective '{match.group(0)}' -> state the measurement",
                                  local_start=match.start(), local_end=match.end())
        for block in self.prose_blocks:
            count = len([s for s in sents if s.block is block])
            if count > 6:
                self.add_block("STE-07", 2, block, f"paragraph of {count} sentences (limit 6)")

    def _score_din(self) -> None:
        sents = self.sentences
        lens = [len(self.word_list(s.text)) for s in sents]
        avg = sum(lens) / len(lens) if lens else 0
        if avg > 15:
            self.add_sentence("DIN-R1", 5, sents[0],
                              f"durchschnittliche Satzlänge {avg:.1f} Wörter (empfohlen 15)")
        for sentence, n in zip(sents, lens):
            if n > 25:
                self.add_sentence("DIN-R1", 2, sentence, f"Satz mit {n} Wörtern (Maximum 25)")
        for sentence in sents:
            n_semi = sentence.text.count(";")
            if n_semi:
                self.add_sentence("DIN-R2", 2 * n_semi, sentence,
                                  f"Semikolon x{n_semi} (ein Satz, ein Gedanke)")
        for sentence in sents:
            hits = DIN_NEGATION_RE.findall(sentence.text)
            if len(hits) >= 2:
                self.add_sentence("DIN-R3", 1, sentence, f"{len(hits)} Verneinungen im Satz")
        passive = 0
        for sentence in sents:
            if DIN_ES_WIRD_RE.match(sentence.text):
                self.add_sentence("DIN-R4", 1, sentence, "'Es wird'-Einstieg ohne Handelnden")
            aux = DIN_AUX_RE.search(sentence.text)
            if aux:
                tail = sentence.text[aux.end():]
                pm = DIN_PARTICIPLE_RE.search(tail)
                if pm and len(tail[:pm.start()].split()) <= 3:
                    passive += 1
                    self.add_sentence("DIN-R4", 0, sentence, "Passiv-Kandidat")
        ratio = passive / len(sents)
        if ratio > 0.25:
            self.add_sentence("DIN-R4", 20, sents[0], f"Passiv-Anteil {ratio:.0%} über 25%")
        elif ratio > 0.15:
            self.add_sentence("DIN-R4", 10, sents[0], f"Passiv-Anteil {ratio:.0%} über 15%")
        for sentence in sents:
            for match in DIN_WUERDE_RE.finditer(sentence.text):
                self.add_sentence("DIN-R5", 1, sentence, "'würde'-Umschreibung -> Hauptverb",
                                  local_start=match.start(), local_end=match.end())
            for pattern, replacement in DIN_ABBREV_RE:
                for match in pattern.finditer(sentence.text):
                    self.add_sentence("DIN-R6", 2, sentence,
                                      f"'{match.group(0)}' ausschreiben ('{replacement}')",
                                      local_start=match.start(), local_end=match.end())
            for match in DIN_NUMBER_WORD_RE.finditer(sentence.text):
                self.add_sentence("DIN-R7", 1, sentence,
                                  f"Zahlwort '{match.group(0)}' als Ziffer schreiben",
                                  local_start=match.start(), local_end=match.end())
            for pattern, replacement in DIN_HIDDEN_RES:
                for match in pattern.finditer(sentence.text):
                    self.add_sentence("DIN-R8", 2, sentence,
                                      f"'{match.group(0)}' -> '{replacement}'",
                                      local_start=match.start(), local_end=match.end())
            for match in DIN_FOREIGN_RE.finditer(sentence.text):
                self.add_sentence("DIN-R8", 2, sentence,
                                  f"Fremdwort '{match.group(0)}' -> bekanntes Wort",
                                  local_start=match.start(), local_end=match.end())
        for block in self.prose_blocks:
            count = len(self.word_list(block.text))
            if count > 120:
                self.add_block("DIN-R9", 2, block, f"Absatz mit {count} Wörtern (Maximum 120)")
        doc_words = self._doc_words()
        if doc_words > 300 and not self.doc.headings:
            self.add_sentence("DIN-R9", 10, sents[0], f"{doc_words} Wörter ohne Überschriften")
        for heading in self.doc.headings:
            core = re.sub(r"[^A-Za-zÜÖÄäöüß ]", "", heading.text).strip().lower()
            if core in DIN_GENERIC_HEADINGS:
                self.add_heading("DIN-R9", 2, heading, f"generische Überschrift '{heading.text}'")


def band_for(score: int | None, bar: int = 80) -> str:
    if score is None:
        return "exempt"
    green_at = min(100, max(90, bar))
    if score >= green_at:
        return "green"
    if score >= bar:
        return "pass"
    return "below_bar"


def score_text_engine(raw: str, config: EngineConfig) -> dict[str, Any]:
    return ScoringEngine(raw, config).score()
