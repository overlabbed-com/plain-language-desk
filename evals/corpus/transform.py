"""Deterministic snapshot normalization for the public evaluation corpus.

This file is part of the corpus provenance contract.  Every snapshot manifest
record carries the SHA-256 of this file as ``transform_sha256``.  Editing this
module changes the recorded transform hash and fails corpus validation until
all affected records are re-issued with a new transform version.
"""

from __future__ import annotations

import html
import re

TRANSFORM_VERSION = "pld-transform-1"


def _normalize_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    out = "\n".join(lines)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip() + "\n" if out.strip() else ""


def text_normalize_v1(raw: bytes) -> str:
    """Decode UTF-8 and apply conservative whitespace normalization."""
    return _normalize_text(raw.decode("utf-8"))


def _strip_templates(text: str) -> str:
    previous = None
    while previous != text:
        previous = text
        text = re.sub(r"\{\{[^{}]*\}\}", " ", text)
    return text


def _strip_tables(text: str) -> str:
    return re.sub(r"\{\|[^{}]*\|\}", " ", text, flags=re.S)


def wikitext_to_text_v1(raw: bytes) -> str:
    """Convert MediaWiki wikitext to readable Markdown-ish plain text."""
    text = raw.decode("utf-8")
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"<ref\b[^>]*/>", " ", text, flags=re.I)
    text = re.sub(r"<ref\b[^>]*>.*?</ref>", " ", text, flags=re.I | re.S)
    text = _strip_templates(text)
    text = _strip_tables(text)
    text = re.sub(r"\[\[(?:Category|File|Image):[^\]]*\]\]", " ", text, flags=re.I)
    text = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", text)
    text = re.sub(r"\[\[([^\]]+)\]\]", lambda m: m.group(1).replace("_", " "), text)
    text = re.sub(r"\[https?://\S+\s+([^\]]+)\]", r"\1", text)
    text = re.sub(r"\[https?://\S+\]", " ", text)
    text = re.sub(r"^(\s*)(={1,6})\s*(.+?)\s*\2\s*$", lambda m: f"{m.group(1)}{'#' * max(2, len(m.group(2))) } {m.group(3)}", text, flags=re.M)
    text = re.sub(r"'''''|'''|''", "", text)
    text = re.sub(r"^\s*([*#])\s+", "- ", text, flags=re.M)
    text = re.sub(r"<[^>\n]+>", " ", text)
    text = html.unescape(text)
    return _normalize_text(text)


TRANSFORMS = {
    "text-normalize-v1": text_normalize_v1,
    "wikitext-to-text-v1": wikitext_to_text_v1,
}


def transform(raw: bytes, version: str) -> str:
    try:
        fn = TRANSFORMS[version]
    except KeyError as exc:
        raise ValueError(f"unknown transform version: {version}") from exc
    return fn(raw)
