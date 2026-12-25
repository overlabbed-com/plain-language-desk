"""Deterministic, opt-in editorial-register advisories.

These findings name formulaic wording for a reviewer. They do not score a
text, rewrite it, or claim who wrote it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .scoring_engine import parse_document, quote_spans

RULE_PACK = "editorial-register"
RULE_PACK_VERSION = "1.0.0"
NOTICE = (
    "These findings point to possible formulaic wording. "
    "They do not show who or what wrote the text."
)


@dataclass(frozen=True)
class EditorialRule:
    rule: str
    title: str
    message: str
    pattern: re.Pattern[str]


_RAW_RULES = (
    EditorialRule('assistant-residue', 'Assistant-style social wrapper', 'This looks like a conversational wrapper. State the point without the greeting or offer.', "(?i)\\b(?:great question|you(?:'re| are) absolutely right|i hope this helps|hope this helps|i(?:'d| would) be happy to help|let me know if you(?:'d| would) like|would you like me to|i(?:'m| am) just an ai|as an ai language model)\\b"),
    EditorialRule('knowledge-limit-disclaimer', 'Knowledge-limit disclaimer', "This describes a model limit, not the document's subject. Remove it, or state the evidence gap plainly.", "(?i)\\b(?:as of my (?:last )?(?:knowledge|training)|knowledge cutoff|training cutoff|i (?:don't|do not) have access to (?:real-time|the internet|current)|i cannot browse|my training data)\\b"),
    EditorialRule('stock-ai-phrasing', 'Stock AI phrasing', 'This is a stock phrase that adds little. Say what happened in plain words.', "(?i)\\bdelv(?:e|es|ed|ing)\\b|\\b(?:rich|complex|intricate|vibrant|broader) tapestry\\b|\\b(?:a|is a|stands as a) testament to\\b|\\bin today'?s fast[- ]paced\\b|\\bever[- ](?:evolving|changing|growing) landscape\\b|\\bnavigat(?:e|es|ing) the (?:complex|complexities|ever)\\b|\\bat the end of the day,\\b"),
    EditorialRule('staged-opener', 'Staged opener', 'This announces the next point rather than making it. Start with the point.', "(?i)\\b(?:here(?:'s| is) what you need to know|here(?:'s| is) the thing|let(?:'s| us) (?:dive in|dive deeper|unpack this|break this down)|in today(?:'s| is) fast[- ]paced|without further ado)\\b"),
    EditorialRule('dramatic-closer', 'Dramatic closer', 'This repeats the point for emphasis. Let the result stand on its own.', "(?i)\\b(?:that(?:'s| is) the real (?:win|point|lesson)|let that sink in|that(?:'s| is) the kind of (?:change|thing)|this matters because)\\b"),
    EditorialRule('borrowed-authority', 'Borrowed authority', 'This appeals to unnamed experts. Name the source and what it said, or remove the claim.', '(?i)\\b(?:experts (?:argue|say|agree|suggest)|industry reports?|observers (?:have )?(?:cited|note[d]?)|studies (?:show|suggest|indicate)|research shows)\\b'),
    EditorialRule('inflated-significance', 'Inflated significance', 'This claims more weight than the event may deserve. State the change plainly.', '(?i)\\b(?:fundamentally (?:reshape|transform|change)|define the next era|change everything|marks? a pivotal moment|a game[- ]changer)\\b'),
    EditorialRule('sales-language', 'Sales language', 'This promotional word can be replaced with a concrete description.', '(?i)\\b(?:breathtaking|nestled in the heart of|must-visit|unmatched (?:guest )?experience|world-class|unparalleled)\\b'),
    EditorialRule('arguing-with-no-one', 'Arguing with no one', 'This answers an objection no one raised. State the point directly.', "(?i)\\b(?:i(?:'m| am) not saying|don'?t get me wrong|some might say|a tempting approach would be|one could argue)\\b"),
    EditorialRule('fake-candid-opener', 'Fake-candid opener', 'This sounds candid without adding information. State the point.', "(?i)\\bto be honest\\b|\\bI'll be honest\\b|\\bthe honest answer is\\b|(?:^|[.!?]\\s+)Honestly\\?"),
    EditorialRule('not-x-not-y-fragment', 'Not-X-not-Y fragment', 'This fragment sequence repeats a contrast. Write one direct sentence.', "(?i)\\bNot [^.?!\\n]{1,40}\\. Not [^.?!\\n]{1,40}\\.\\s*(?:Just|It's|A|An)\\b"),
    EditorialRule('drama-question', 'Drama question', 'This question announces a reveal. State the answer.', '(?i)\\bThe (?:result|kicker|catch|problem|truth|worst part|best part|scary part|crazy part)\\?'),
    EditorialRule('worth-noting-filler', 'Worth-noting filler', 'This phrase delays the point. Remove it and state the point.', "(?i)\\b(it'?s worth noting|it bears mentioning)\\b|(?:^|\\. )(Importantly|Interestingly|Notably),"),
    EditorialRule('kicker-suspense', 'Kicker suspense', 'This delays the point for effect. State it directly.', "(?i)\\bhere'?s the (?:kicker|deal)\\b|\\bhere'?s the thing\\b|\\bhere'?s (?:where it gets interesting|what most people miss)\\b"),
    EditorialRule('imagine-a-world', 'Imagine-a-world framing', 'This hypothetical framing adds no fact. Describe the real situation.', '(?i)\\bimagine a world where\\b|\\bin that world,\\b'),
    EditorialRule('truth-is-simple-assertion', 'Truth-is-simple assertion', 'This says the answer is simple without giving it. State the claim.', '(?i)\\bthe (?:reality|truth|answer) is simple\\b|\\bhistory is (?:clear|unambiguous)\\b|\\bthe (?:metrics|examples|data) are clear\\b'),
)

RULES = tuple(
    EditorialRule(rule.rule, rule.title, rule.message,
                  re.compile(rule.pattern, re.IGNORECASE))
    for rule in _RAW_RULES
)
RULE_IDS = tuple(rule.rule for rule in RULES)


def _line_column(text: str, offset: int) -> tuple[int, int]:
    return text.count("\n", 0, offset) + 1, offset - text.rfind("\n", 0, offset)


def _search_copy(raw: str) -> str:
    """Return a same-length copy that only contains non-quoted prose."""
    doc = parse_document(raw)
    chars = list(raw)
    for line in doc.lines:
        chars[line.start:line.start + len(line.masked)] = line.masked
    for span in quote_spans(doc):
        for index in range(span.start, span.end):
            if chars[index] not in "\r\n":
                chars[index] = " "
    return "".join(chars)


def find_findings(text: str) -> list[dict[str, Any]]:
    """Return advisory findings with exact source offsets and no scoring effect."""
    search = _search_copy(text)
    unique: set[tuple[int, int, str]] = set()
    findings: list[dict[str, Any]] = []
    for rule in RULES:
        for match in rule.pattern.finditer(search):
            if match.end() <= match.start():
                continue
            key = (match.start(), match.end(), rule.rule)
            if key in unique:
                continue
            unique.add(key)
            line, column = _line_column(text, match.start())
            findings.append({
                "rule": rule.rule,
                "title": rule.title,
                "message": rule.message,
                "start": match.start(),
                "end": match.end(),
                "line": line,
                "column": column,
                "evidence": text[match.start():match.end()],
            })
    findings.sort(key=lambda item: (item["start"], item["rule"]))
    return findings


def build_block(text: str, language: str) -> dict[str, Any]:
    """Return the optional top-level block for a resolved language."""
    block: dict[str, Any] = {
        "status": "not_applicable" if language != "en" else "checked",
        "advisory": True,
        "rule_pack": RULE_PACK,
        "rule_pack_version": RULE_PACK_VERSION,
        "notice": NOTICE,
        "findings": [],
    }
    if language != "en":
        block["reason_code"] = "language_unsupported"
        return block
    block["findings"] = find_findings(text)
    return block
