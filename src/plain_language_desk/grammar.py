"""Separate deterministic grammar and terminology pass (R-34).

The pass is off by default. It runs a deterministic local rule and lexicon
engine, or an optional local/in-cluster LanguageTool sidecar. It never changes
the plain-language score, bar, band, or passed value, and it never logs
document text.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import os
import re
import time
from dataclasses import dataclass, fields
from typing import Any, Callable, Mapping
from urllib.parse import urlparse

import httpx

from .runtime import log_event, metrics
from .scoring_engine import parse_document

TOOL_NAME = "plain-language-desk-rules"
TOOL_VERSION = "1.0.0"
LANGUAGETOOL_TOOL_NAME = "languagetool"
CATEGORIES = ("spelling", "grammar", "punctuation", "terminology", "style")

MISSPELLINGS: dict[str, str] = {
    "accomodate": "accommodate",
    "acheive": "achieve",
    "adress": "address",
    "alot": "a lot",
    "arguement": "argument",
    "begining": "beginning",
    "beleive": "believe",
    "buisness": "business",
    "calender": "calendar",
    "cemetary": "cemetery",
    "changable": "changeable",
    "comming": "coming",
    "concious": "conscious",
    "decieve": "deceive",
    "definately": "definitely",
    "embarass": "embarrass",
    "enviroment": "environment",
    "existance": "existence",
    "foriegn": "foreign",
    "freind": "friend",
    "gaurd": "guard",
    "goverment": "government",
    "grammer": "grammar",
    "happend": "happened",
    "harrass": "harass",
    "immediatly": "immediately",
    "independant": "independent",
    "intrest": "interest",
    "knowlege": "knowledge",
    "lisence": "license",
    "maintainance": "maintenance",
    "millitary": "military",
    "mispell": "misspell",
    "neccessary": "necessary",
    "noticable": "noticeable",
    "occassion": "occasion",
    "occured": "occurred",
    "occurence": "occurrence",
    "offcial": "official",
    "paralell": "parallel",
    "persistant": "persistent",
    "priviledge": "privilege",
    "proffesional": "professional",
    "publically": "publicly",
    "questionaire": "questionnaire",
    "reccomend": "recommend",
    "recieve": "receive",
    "recieved": "received",
    "recieves": "receives",
    "recomend": "recommend",
    "refered": "referred",
    "refering": "referring",
    "relevent": "relevant",
    "rythm": "rhythm",
    "seige": "siege",
    "seperate": "separate",
    "seperated": "separated",
    "strenght": "strength",
    "sucess": "success",
    "succesful": "successful",
    "sucessful": "successful",
    "sucessfully": "successfully",
    "supercede": "supersede",
    "teh": "the",
    "thier": "their",
    "threshhold": "threshold",
    "tommorow": "tomorrow",
    "transfered": "transferred",
    "truely": "truly",
    "untill": "until",
    "weild": "wield",
    "whereever": "wherever",
    "wierd": "weird",
    "wich": "which",
    "writting": "writing",
}

TERMINOLOGY: dict[str, str] = {
    "administrate": "administer",
    "irregardless": "regardless",
    "orientate": "orient",
    "preventative": "preventive",
    "supposably": "supposedly",
    "utilise": "use",
    "utilises": "uses",
    "utilised": "used",
    "utilize": "use",
    "utilized": "used",
    "utilizes": "uses",
    "utilizing": "using",
}

CONTRACTIONS: dict[str, str] = {
    "arent": "aren't",
    "cant": "can't",
    "couldnt": "couldn't",
    "didnt": "didn't",
    "doesnt": "doesn't",
    "dont": "don't",
    "havent": "haven't",
    "hasnt": "hasn't",
    "isnt": "isn't",
    "shouldnt": "shouldn't",
    "thats": "that's",
    "theyre": "they're",
    "wasnt": "wasn't",
    "werent": "weren't",
    "wont": "won't",
    "wouldnt": "wouldn't",
    "youre": "you're",
}

A_EXCEPTIONS = {
    "one", "once", "user", "users", "unique", "uniquely", "uniform", "uniforms",
    "universal", "universally", "universe", "university", "universities", "unit",
    "units", "united", "union", "unions", "unison", "utility", "utilities",
    "useful", "usefully", "use", "uses", "used", "using", "usual", "usually",
    "usurp", "ubiquitous", "european", "europeans", "eulogy", "euphemism",
    "euphemisms", "ukulele", "utopia", "utopian", "uranium", "urinal", "url",
    "urls", "urn", "urns", "usage", "usb",
}
AN_EXCEPTIONS = {
    "hour", "hours", "honest", "honestly", "honesty", "honor", "honors",
    "honoring", "honour", "honours", "heir", "heirs", "honorable", "honourable",
}

_WORD_RE = re.compile(r"[A-Za-z]+")
_A_AN_RE = re.compile(r"\b(A|a|An|an)\s+([a-z][a-z'-]*)\b")
_MISSING_AFTER_PUNCT_RE = re.compile(r"([,;:])([A-Za-z])")
_MISSING_AFTER_PERIOD_RE = re.compile(r"([a-z])\.([A-Z][a-z])")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"([ \t]+)([,;:!?])")
_SPACE_BEFORE_PERIOD_RE = re.compile(r"(?<=[A-Za-z])([ \t]+)\.(?=\s|$)")


def _case_like(original: str, replacement: str) -> str:
    if original.isupper() and len(original) > 1:
        return replacement.upper()
    if original[:1].isupper():
        return replacement[:1].upper() + replacement[1:]
    return replacement


def _format_message(template: str, match: re.Match[str]) -> str:
    return re.sub(r"\{(\d+)\}", lambda item: match.group(int(item.group(1))) or "", template)


def _fix_its(match: re.Match[str]) -> str:
    prefix = "It's" if match.group(0)[:1].isupper() else "it's"
    return f"{prefix} {match.group(1)}"


def _fix_your_welcome(match: re.Match[str]) -> str:
    return f"{'You' if match.group(1)[:1].isupper() else 'you'}{chr(39)}re {match.group(2)}"


def _fix_your_to(match: re.Match[str]) -> str:
    prefix = "You're" if match.group(1)[:1].isupper() else "you're"
    return f"{prefix} {match.group(2)} {match.group(3)}"


def _fix_their_is(match: re.Match[str]) -> str:
    word = "There" if match.group(1)[:1].isupper() else "there"
    return f"{word} {match.group(2)}"


def _fix_there_own(match: re.Match[str]) -> str:
    word = "Their" if match.group(1)[:1].isupper() else "their"
    return f"{word} {match.group(2)}"


def _fix_contraction(match: re.Match[str]) -> str:
    original = match.group(1)
    return _case_like(original, CONTRACTIONS[original.casefold()])


def _fix_article(match: re.Match[str]) -> str | None:
    article, word = match.group(1), match.group(2)
    lowered_word = word.casefold()
    lowered_article = article.casefold()
    if lowered_article == "a":
        if lowered_word[:1] in "aeiou" and lowered_word not in A_EXCEPTIONS:
            return f"{_case_like(article, 'an')} {word}"
        return None
    if lowered_article == "an":
        if lowered_word in A_EXCEPTIONS or (lowered_word[:1] not in "aeiou" and lowered_word not in AN_EXCEPTIONS):
            return f"{_case_like(article, 'a')} {word}"
        return None
    return None


_GRAMMAR_RULES: list[dict[str, Any]] = [
    {
        "rule_id": "REPEATED_WORD",
        "category": "grammar",
        "pattern": r"\b([A-Za-z][A-Za-z']*)([ \t]+)(\1)\b",
        "flags": re.IGNORECASE,
        "replacement": r"\1",
        "message": "Repeated word '{1}'.",
    },
    {
        "rule_id": "SUBJECT_VERB_AGREEMENT",
        "category": "grammar",
        "pattern": r"\b(he|she|it)\s+don['\u2019]t\b",
        "flags": re.IGNORECASE,
        "replacement": r"\1 doesn't",
        "message": "Use 'doesn't' with '{1}'.",
    },
    {
        "rule_id": "SUBJECT_VERB_AGREEMENT",
        "category": "grammar",
        "pattern": r"\b(he|she|it)\s+do\s+not\b",
        "flags": re.IGNORECASE,
        "replacement": r"\1 does not",
        "message": "Use 'does not' with '{1}'.",
    },
    {
        "rule_id": "SUBJECT_VERB_WERE",
        "category": "grammar",
        "pattern": r"\b(they|we|you)\s+was\b",
        "flags": re.IGNORECASE,
        "replacement": r"\1 were",
        "message": "Use 'were' with '{1}'.",
    },
    {
        "rule_id": "COULD_OF",
        "category": "grammar",
        "pattern": r"\b(could|should|would|must|might)\s+of\b",
        "flags": re.IGNORECASE,
        "replacement": r"\1 have",
        "message": "Use '{1} have', not '{1} of'.",
    },
    {
        "rule_id": "ITS_ITS",
        "category": "grammar",
        "pattern": r"\bits\s+(a|an|the|not|been|possible|necessary|likely|important)\b",
        "flags": re.IGNORECASE,
        "replacement": _fix_its,
        "message": "Use 'it's' for 'it is'.",
    },
    {
        "rule_id": "THEN_THAN",
        "category": "grammar",
        "pattern": r"\b(more|less|rather|other|better|worse|greater|fewer|bigger|smaller|sooner|older|younger|higher|lower|cheaper|faster|slower)\s+then\b",
        "flags": re.IGNORECASE,
        "replacement": r"\1 than",
        "message": "Use 'than' for comparison after '{1}'.",
    },
    {
        "rule_id": "YOUR_YOURE",
        "category": "grammar",
        "pattern": r"\b(your)\s+(welcome)\b",
        "flags": re.IGNORECASE,
        "replacement": _fix_your_welcome,
        "message": "Use 'you're' for 'you are'.",
    },
    {
        "rule_id": "YOUR_YOURE",
        "category": "grammar",
        "pattern": r"\b(your)\s+(going|coming)\s+(to)\b",
        "flags": re.IGNORECASE,
        "replacement": _fix_your_to,
        "message": "Use 'you're' for 'you are'.",
    },
    {
        "rule_id": "THEIR_THERE",
        "category": "grammar",
        "pattern": r"\b(their)\s+(is|are|was|were)\b",
        "flags": re.IGNORECASE,
        "replacement": _fix_their_is,
        "message": "Use 'there' for existence, not 'their'.",
    },
    {
        "rule_id": "THEIR_THERE",
        "category": "grammar",
        "pattern": r"\b(there)\s+(own)\b",
        "flags": re.IGNORECASE,
        "replacement": _fix_there_own,
        "message": "Use 'their own', not 'there own'.",
    },
    {
        "rule_id": "THEIR_THERE",
        "category": "grammar",
        "pattern": r"\b(they're)\s+(own)\b",
        "flags": re.IGNORECASE,
        "replacement": _fix_there_own,
        "message": "Use 'their own', not 'they're own'.",
    },
    {
        "rule_id": "HAS_WENT",
        "category": "grammar",
        "pattern": r"\b(have|has|had)\s+went\b",
        "flags": re.IGNORECASE,
        "replacement": r"\1 gone",
        "message": "Use '{1} gone', not '{1} went'.",
    },
    {
        "rule_id": "MISSING_APOSTROPHE",
        "category": "grammar",
        "pattern": r"\b(" + "|".join(sorted(CONTRACTIONS, key=len, reverse=True)) + r")\b",
        "flags": re.IGNORECASE,
        "replacement": _fix_contraction,
        "message": "Add the missing apostrophe: '{1}'.",
    },
]

_PUNCTUATION_RULES: list[dict[str, Any]] = [
    {
        "rule_id": "MISSING_SPACE_AFTER_PUNCTUATION",
        "category": "punctuation",
        "pattern": _MISSING_AFTER_PUNCT_RE.pattern,
        "replacement": r"\1 \2",
        "message": "Add a space after '{1}'.",
    },
    {
        "rule_id": "MISSING_SPACE_AFTER_PERIOD",
        "category": "punctuation",
        "pattern": _MISSING_AFTER_PERIOD_RE.pattern,
        "replacement": r"\1. \2",
        "message": "Add a space after the period.",
    },
    {
        "rule_id": "SPACE_BEFORE_PUNCTUATION",
        "category": "punctuation",
        "pattern": _SPACE_BEFORE_PUNCT_RE.pattern,
        "replacement": r"\2",
        "message": "Remove the space before '{2}'.",
    },
    {
        "rule_id": "SPACE_BEFORE_PUNCTUATION",
        "category": "punctuation",
        "pattern": _SPACE_BEFORE_PERIOD_RE.pattern,
        "replacement": ".",
        "message": "Remove the space before '.'.",
    },
]

for _rule in _GRAMMAR_RULES:
    _rule["compiled"] = re.compile(_rule["pattern"], _rule.get("flags", 0))
for _rule in _PUNCTUATION_RULES:
    _rule["compiled"] = re.compile(_rule["pattern"])


def _compute_digest() -> str:
    payload = {
        "tool": TOOL_NAME,
        "version": TOOL_VERSION,
        "misspellings": MISSPELLINGS,
        "terminology": TERMINOLOGY,
        "contractions": CONTRACTIONS,
        "grammar": [(rule["rule_id"], rule["category"], rule["pattern"]) for rule in _GRAMMAR_RULES],
        "punctuation": [(rule["rule_id"], rule["category"], rule["pattern"]) for rule in _PUNCTUATION_RULES],
        "articles": "ARTICLE_A_AN",
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


TOOL_DIGEST = _compute_digest()


class GrammarConfigError(ValueError):
    """Configuration problem that maps to an ``unavailable`` reason code."""

    def __init__(self, reason_code: str, message: str = ""):
        super().__init__(message or reason_code)
        self.reason_code = reason_code


@dataclass(frozen=True)
class GrammarConfig:
    enabled: bool = False
    timeout: float = 5.0
    max_chars: int = 100_000
    languagetool_url: str = ""
    language: str = "en-US"
    expected_version: str = ""
    expected_digest: str = ""
    autofix_enabled: bool = False


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_number(name: str, default: Any, cast: Any) -> Any:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return cast(raw)
    except ValueError as exc:
        raise GrammarConfigError("misconfigured", f"{name} must be numeric") from exc


def load_grammar_config() -> GrammarConfig:
    """Build a config from GRAMMAR_* environment variables."""
    enabled = _env_bool("GRAMMAR_CHECK_ENABLED", False)
    autofix_enabled = _env_bool("GRAMMAR_AUTOFIX_ENABLED", False)
    languagetool_url = os.environ.get("GRAMMAR_LANGUAGETOOL_URL", "").strip()
    if not enabled:
        return GrammarConfig(enabled=False, autofix_enabled=autofix_enabled, languagetool_url=languagetool_url)
    return GrammarConfig(
        enabled=True,
        timeout=_env_number("GRAMMAR_TIMEOUT", 5.0, float),
        max_chars=_env_number("GRAMMAR_MAX_CHARS", 100_000, int),
        languagetool_url=languagetool_url,
        language=os.environ.get("GRAMMAR_LANGUAGE", "en-US").strip() or "en-US",
        expected_version=os.environ.get("GRAMMAR_EXPECTED_VERSION", "").strip(),
        expected_digest=os.environ.get("GRAMMAR_EXPECTED_DIGEST", "").strip(),
        autofix_enabled=autofix_enabled,
    )


def _resolve_grammar_config(config: Any) -> GrammarConfig:
    if config is None:
        return load_grammar_config()
    if isinstance(config, GrammarConfig):
        return config
    if isinstance(config, Mapping):
        known = {item.name for item in fields(GrammarConfig)}
        try:
            return GrammarConfig(**{key: value for key, value in config.items() if key in known})
        except TypeError as exc:
            raise GrammarConfigError("misconfigured", "invalid grammar config") from exc
    raise GrammarConfigError("misconfigured", "config must be a GrammarConfig, mapping, or None")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _host_scope(host: str, ip: Any) -> str:
    if host == "localhost" or (ip is not None and ip.is_loopback):
        return "local"
    if ip is not None:
        return "in_cluster" if (ip.is_private or ip.is_link_local) else "external"
    if host.endswith(".svc") or host.endswith(".svc.cluster.local") or "." not in host:
        return "in_cluster"
    return "external"


def _parse_sidecar_url(url: str) -> tuple[str, str]:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname:
        raise GrammarConfigError("invalid_endpoint", "GRAMMAR_LANGUAGETOOL_URL must be an http or https URL")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise GrammarConfigError("invalid_endpoint", "GRAMMAR_LANGUAGETOOL_URL must not carry credentials, query, or fragment")
    host = parsed.hostname.lower().rstrip(".")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and ip.is_unspecified:
        raise GrammarConfigError("invalid_endpoint", "GRAMMAR_LANGUAGETOOL_URL host is not routable")
    if _host_scope(host, ip) == "external":
        raise GrammarConfigError("external_endpoint_rejected", "grammar sidecar must be loopback or in-cluster")
    if parsed.path in ("", "/"):
        return LANGUAGETOOL_TOOL_NAME, url.strip().rstrip("/") + "/v2/check"
    return LANGUAGETOOL_TOOL_NAME, url.strip()


def validate_grammar_config(config: GrammarConfig) -> tuple[str, str]:
    """Validate config and return ``(tool_name, request_url)``."""
    if not config.enabled:
        raise GrammarConfigError("disabled", "grammar check is disabled")
    if not _is_number(config.timeout) or not 0.05 <= float(config.timeout) <= 60.0:
        raise GrammarConfigError("misconfigured", "GRAMMAR_TIMEOUT is out of bounds")
    if not _is_int(config.max_chars) or not 1 <= int(config.max_chars) <= 1_000_000:
        raise GrammarConfigError("misconfigured", "GRAMMAR_MAX_CHARS is out of bounds")
    url = str(config.languagetool_url or "").strip()
    if url:
        if not str(config.expected_version or "").strip() or not str(config.expected_digest or "").strip():
            raise GrammarConfigError(
                "misconfigured", "LanguageTool sidecar requires pinned expected version and digest"
            )
        return _parse_sidecar_url(url)
    return TOOL_NAME, ""


def _normalize_allowed_terms(allowed_terms: Any) -> tuple[set[str], list[str]]:
    if allowed_terms is None:
        return set(), []
    if isinstance(allowed_terms, Mapping):
        raw_items = list(allowed_terms.keys())
    elif isinstance(allowed_terms, str):
        raw_items = [allowed_terms]
    else:
        try:
            raw_items = list(allowed_terms)
        except TypeError:
            raw_items = []
    terms: list[str] = []
    seen: set[str] = set()
    for item in raw_items[:2000]:
        if not isinstance(item, str):
            continue
        term = item.strip()
        if not term or len(term) > 200:
            continue
        key = term.casefold()
        if key in seen:
            continue
        seen.add(key)
        terms.append(term)
    return seen, terms


def _allowed_spans(text: str, terms: list[str]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for term in terms:
        pattern = re.escape(term)
        if term[:1].isalnum() or term[:1] == "_":
            pattern = r"(?<!\w)" + pattern
        if term[-1:].isalnum() or term[-1:] == "_":
            pattern = pattern + r"(?!\w)"
        for match in re.finditer(pattern, text, re.IGNORECASE):
            spans.append((match.start(), match.end()))
    spans.sort()
    return spans


def _is_whitelisted(
    candidate: dict[str, Any],
    segment: str,
    allowed_tokens: set[str],
    allowed_spans: list[tuple[int, int]],
) -> bool:
    if not allowed_tokens:
        return False
    start, end = candidate["local_start"], candidate["local_end"]
    matched = segment[start:end].casefold()
    if candidate["rule_id"] == "REPEATED_WORD":
        return matched in allowed_tokens
    if candidate["rule_id"] in ("MISSPELLING", "TERM_PREFERRED") and matched in allowed_tokens:
        return True
    for left, right in allowed_spans:
        if start < right and end > left:
            return True
    return False


def _word_candidates(segment: str, mapping: dict[str, str], rule_id: str, category: str, label: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for match in _WORD_RE.finditer(segment):
        word = match.group(0)
        replacement = mapping.get(word.casefold())
        if replacement is None:
            continue
        fixed = _case_like(word, replacement)
        out.append({
            "rule_id": rule_id,
            "category": category,
            "message": f"{label}: '{word}' should be '{fixed}'.",
            "local_start": match.start(),
            "local_end": match.end(),
            "replacement": fixed,
        })
    return out


def _grammar_candidates(segment: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for rule in _GRAMMAR_RULES:
        for match in rule["compiled"].finditer(segment):
            if rule["rule_id"] == "REPEATED_WORD" and match.group(1).casefold() == "had":
                continue
            replacement = rule["replacement"]
            if callable(replacement):
                fixed = replacement(match)
            else:
                fixed = match.expand(replacement)
            out.append({
                "rule_id": rule["rule_id"],
                "category": rule["category"],
                "message": _format_message(rule["message"], match),
                "local_start": match.start(),
                "local_end": match.end(),
                "replacement": fixed,
            })
    return out


def _article_candidates(segment: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for match in _A_AN_RE.finditer(segment):
        fixed = _fix_article(match)
        if fixed is None:
            continue
        article = match.group(1)
        replacement_article = fixed.split(" ", 1)[0]
        out.append({
            "rule_id": "ARTICLE_A_AN",
            "category": "grammar",
            "message": f"Use '{replacement_article}' before '{match.group(2)}'.",
            "local_start": match.start(),
            "local_end": match.end(),
            "replacement": fixed,
        })
    return out


def _punctuation_candidates(segment: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for rule in _PUNCTUATION_RULES:
        for match in rule["compiled"].finditer(segment):
            if rule["rule_id"] == "MISSING_SPACE_AFTER_PUNCTUATION":
                punctuation = match.group(1)
                if punctuation == ":" and match.start() > 0 and segment[match.start() - 1].isupper() and match.group(2).isupper():
                    continue
            replacement = rule["replacement"]
            if callable(replacement):
                fixed = replacement(match)
            else:
                fixed = match.expand(replacement)
            out.append({
                "rule_id": rule["rule_id"],
                "category": rule["category"],
                "message": _format_message(rule["message"], match),
                "local_start": match.start(),
                "local_end": match.end(),
                "replacement": fixed,
            })
    return out


def _line_column(raw: str, offset: int) -> tuple[int, int]:
    offset = max(0, min(offset, len(raw)))
    line = raw.count("\n", 0, offset) + 1
    previous = raw.rfind("\n", 0, offset)
    column = offset - previous
    return line, column


def _is_masked_hole(text: str, sentence: Any, segment: str, start: int, end: int) -> bool:
    char_map = sentence.block.char_map
    for local_index in range(start, end):
        block_index = sentence.block_start + local_index
        if 0 <= block_index < len(char_map):
            raw_index = char_map[block_index]
            if segment[local_index] == " " and raw_index < len(text) and not text[raw_index].isspace():
                return True
    return False


def _builtin_findings(text: str, doc: Any, allowed_terms: Any) -> list[dict[str, Any]]:
    allowed_tokens, allowed_terms_list = _normalize_allowed_terms(allowed_terms)
    findings: list[dict[str, Any]] = []
    for sentence in doc.sentences:
        segment = sentence.text
        if not segment.strip():
            continue
        allowed_spans = _allowed_spans(segment, allowed_terms_list) if allowed_terms_list else []
        candidates: list[dict[str, Any]] = []
        candidates.extend(_word_candidates(segment, MISSPELLINGS, "MISSPELLING", "spelling", "Misspelling"))
        candidates.extend(_word_candidates(segment, TERMINOLOGY, "TERM_PREFERRED", "terminology", "Preferred term"))
        candidates.extend(_grammar_candidates(segment))
        candidates.extend(_article_candidates(segment))
        candidates.extend(_punctuation_candidates(segment))
        for candidate in candidates:
            if _is_whitelisted(candidate, segment, allowed_tokens, allowed_spans):
                continue
            if _is_masked_hole(text, sentence, segment, candidate["local_start"], candidate["local_end"]):
                continue
            raw_start, raw_end = sentence.raw_span_for(candidate["local_start"], candidate["local_end"])
            line, column = _line_column(text, raw_start)
            findings.append({
                "rule_id": candidate["rule_id"],
                "category": candidate["category"],
                "message": candidate["message"],
                "start": raw_start,
                "end": raw_end,
                "line": line,
                "column": column,
                "evidence": text[raw_start:raw_end],
                "replacement": candidate["replacement"],
            })
    findings.sort(key=lambda item: (item["start"], item["end"], item["rule_id"]))
    return findings


def _utf16_to_index(text: str, offset_units: int) -> int:
    if offset_units < 0:
        raise ValueError("negative UTF-16 offset")
    units = 0
    index = 0
    for char in text:
        if units == offset_units:
            return index
        if units > offset_units:
            raise ValueError("offset splits a surrogate pair")
        units += 2 if ord(char) > 0xFFFF else 1
        index += 1
    if units == offset_units:
        return index
    raise ValueError("offset beyond text")


def _languagetool_category(match: Mapping[str, Any]) -> str:
    rule = match.get("rule") if isinstance(match.get("rule"), Mapping) else {}
    category = rule.get("category") if isinstance(rule.get("category"), Mapping) else {}
    haystack = " ".join([
        str(category.get("id", "")),
        str(category.get("name", "")),
        str(rule.get("issueType", "")),
    ]).upper()
    issue = str(rule.get("issueType", "")).casefold()
    if "TYPO" in haystack or "SPELL" in haystack or issue == "misspelling":
        return "spelling"
    if "PUNCT" in haystack or issue == "typographical":
        return "punctuation"
    if "TERM" in haystack:
        return "terminology"
    if "STYLE" in haystack or "REDUND" in haystack or "WORDINESS" in haystack or "PLAIN" in haystack or issue == "style":
        return "style"
    if "GRAMMAR" in haystack or "CONFUSED" in haystack or issue in ("grammar", "duplication"):
        return "grammar"
    return "grammar"


def _languagetool_findings(
    text: str,
    doc: Any,
    submitted: str,
    segments: list[tuple[int, int, Any]],
    matches: list[Any],
    allowed_terms: Any,
) -> list[dict[str, Any]]:
    allowed_tokens, allowed_terms_list = _normalize_allowed_terms(allowed_terms)
    allowed_raw_spans = _allowed_spans(text, allowed_terms_list) if allowed_terms_list else []
    findings: list[dict[str, Any]] = []
    for match in matches:
        if not isinstance(match, Mapping):
            continue
        offset_units = match.get("offset")
        length_units = match.get("length")
        if not isinstance(offset_units, int) or isinstance(offset_units, bool):
            continue
        if not isinstance(length_units, int) or isinstance(length_units, bool) or length_units <= 0:
            continue
        try:
            start_index = _utf16_to_index(submitted, offset_units)
            end_index = _utf16_to_index(submitted, offset_units + length_units)
        except ValueError:
            continue
        segment = None
        for seg_start, seg_end, sentence in segments:
            if seg_start <= start_index < seg_end and end_index <= seg_end:
                segment = (seg_start, sentence)
                break
        if segment is None:
            continue
        seg_start, sentence = segment
        local_start = start_index - seg_start
        local_end = end_index - seg_start
        raw_start, raw_end = sentence.raw_span_for(local_start, local_end)
        if raw_start < 0 or raw_end > len(text) or raw_end <= raw_start:
            continue
        evidence = text[raw_start:raw_end]
        if evidence.casefold() in allowed_tokens:
            continue
        if any(raw_start < right and raw_end > left for left, right in allowed_raw_spans):
            continue
        rule = match.get("rule") if isinstance(match.get("rule"), Mapping) else {}
        rule_id = str(rule.get("id") or "LANGUAGETOOL")
        message = match.get("message") or match.get("shortMessage") or rule.get("description") or "Grammar issue"
        replacements = match.get("replacements")
        replacement: str | None = None
        if isinstance(replacements, list):
            for item in replacements:
                if isinstance(item, Mapping) and isinstance(item.get("value"), str):
                    replacement = item["value"]
                    break
        line, column = _line_column(text, raw_start)
        findings.append({
            "rule_id": rule_id,
            "category": _languagetool_category(match),
            "message": str(message)[:500],
            "start": raw_start,
            "end": raw_end,
            "line": line,
            "column": column,
            "evidence": evidence,
            "replacement": replacement,
        })
    findings.sort(key=lambda item: (item["start"], item["end"], item["rule_id"]))
    return findings


def _submitted_prose(doc: Any) -> tuple[str, list[tuple[int, int, Any]]]:
    parts: list[str] = []
    segments: list[tuple[int, int, Any]] = []
    offset = 0
    for sentence in doc.sentences:
        if not sentence.text:
            continue
        if parts:
            parts.append("\n")
            offset += 1
        segments.append((offset, offset + len(sentence.text), sentence))
        parts.append(sentence.text)
        offset += len(sentence.text)
    return "".join(parts), segments


def _block(
    status: str,
    tool: str,
    version: str | None,
    digest: str | None,
    findings: list[dict[str, Any]],
    mechanics_passed: bool,
    reason_code: str,
) -> dict[str, Any]:
    return {
        "status": status,
        "tool": tool,
        "version": version,
        "digest": digest,
        "findings": findings,
        "mechanics_passed": mechanics_passed,
        "reason_code": reason_code,
    }


def _log_grammar(
    status: str,
    reason_code: str,
    tool: str,
    version: str | None,
    started: float,
    findings: list[dict[str, Any]] | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    tool_label = tool or "unknown"
    version_label = version or "unknown"
    metrics.inc("grammar_check_status_total", labels={"status": status, "tool": tool_label, "version": version_label})
    if status == "checked" and findings:
        for finding in findings:
            metrics.inc(
                "grammar_check_findings_total",
                1,
                labels={"category": finding["category"], "tool": tool_label, "version": version_label},
            )
    fields: dict[str, Any] = {
        "status": status,
        "reason_code": reason_code,
        "tool": tool_label,
        "version": version_label,
        "findings": len(findings or []),
        "duration_ms": round((time.monotonic() - started) * 1000, 2),
    }
    if extra:
        fields.update({key: value for key, value in extra.items() if value is not None})
    log_event("grammar_check", **fields)


def _unavailable(tool: str, version: str | None, digest: str | None, reason_code: str) -> dict[str, Any]:
    return _block("unavailable", tool, version, digest, [], False, reason_code)


def _tool_hint(config: Any) -> str:
    try:
        url = str(getattr(config, "languagetool_url", "") or "").strip()
    except Exception:
        url = ""
    return LANGUAGETOOL_TOOL_NAME if url else TOOL_NAME


def _builtin_version_checks(config: GrammarConfig) -> str | None:
    if config.expected_version and config.expected_version != TOOL_VERSION:
        return "version_mismatch"
    if config.expected_digest and config.expected_digest != TOOL_DIGEST:
        return "digest_mismatch"
    return None


def _evaluate_core(
    text: str,
    allowed_terms: Any,
    config: GrammarConfig,
    tool: str,
    request_url: str,
) -> dict[str, Any]:
    if tool == TOOL_NAME:
        version_reason = _builtin_version_checks(config)
        if version_reason is not None:
            return _unavailable(TOOL_NAME, TOOL_VERSION, TOOL_DIGEST, version_reason)
        doc = parse_document(text)
        findings = _builtin_findings(text, doc, allowed_terms)
        mechanics = len(findings) == 0
        return _block("checked", TOOL_NAME, TOOL_VERSION, TOOL_DIGEST, findings, mechanics, "ok" if mechanics else "findings_found")

    doc = parse_document(text)
    submitted, segments = _submitted_prose(doc)
    if not submitted:
        return _block("checked", LANGUAGETOOL_TOOL_NAME, config.expected_version or None, config.expected_digest or None, [], True, "ok")
    try:
        timeout = httpx.Timeout(float(config.timeout))
        with httpx.Client(timeout=timeout) as client:
            response = client.post(request_url, data={"text": submitted, "language": config.language})
            status_code = response.status_code
            headers = {key.lower(): value for key, value in response.headers.items()}
            body = response.content
    except httpx.TimeoutException:
        raise TimeoutError("grammar sidecar timed out")
    except httpx.HTTPError as exc:
        raise ConnectionError("grammar sidecar request failed") from exc
    if status_code < 200 or status_code >= 300:
        raise ConnectionError("grammar sidecar returned an error status")
    try:
        decoded = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("grammar sidecar returned invalid JSON") from exc
    if not isinstance(decoded, Mapping):
        raise ValueError("grammar sidecar returned an invalid response")
    software = decoded.get("software") if isinstance(decoded.get("software"), Mapping) else {}
    version = software.get("version")
    version_text = str(version) if version is not None else None
    if config.expected_version and version_text != config.expected_version:
        block = _unavailable(LANGUAGETOOL_TOOL_NAME, version_text, None, "version_mismatch")
        block["_mismatch"] = {"expected_version": config.expected_version, "actual_version": version_text}
        return block
    reported_digest = decoded.get("digest") or decoded.get("image_digest") or headers.get("x-tool-digest")
    digest_text = str(reported_digest) if reported_digest else None
    if config.expected_digest and digest_text != config.expected_digest:
        block = _unavailable(LANGUAGETOOL_TOOL_NAME, version_text, digest_text, "digest_mismatch")
        block["_mismatch"] = {"expected_digest": config.expected_digest, "actual_digest": digest_text}
        return block
    matches = decoded.get("matches", [])
    if not isinstance(matches, list):
        raise ValueError("grammar sidecar matches must be a list")
    findings = _languagetool_findings(text, doc, submitted, segments, matches, allowed_terms)
    mechanics = len(findings) == 0
    return _block("checked", LANGUAGETOOL_TOOL_NAME, version_text, digest_text, findings, mechanics, "ok" if mechanics else "findings_found")


def _emit_block(
    block: dict[str, Any],
    started: float,
    *,
    tool: str,
    version: str | None,
) -> dict[str, Any]:
    mismatch = block.pop("_mismatch", None)
    _log_grammar(
        block["status"],
        block["reason_code"],
        block.get("tool") or tool,
        block.get("version") if block.get("version") is not None else version,
        started,
        findings=block.get("findings"),
        extra=mismatch,
    )
    return block


def evaluate_grammar(text: str, *, allowed_terms: Any = None, config: Any = None) -> dict[str, Any]:
    """Return the separate ``grammar``/``mechanics`` block for a document."""
    started = time.monotonic()
    try:
        cfg = _resolve_grammar_config(config)
    except GrammarConfigError as exc:
        block = _unavailable(TOOL_NAME, None, None, exc.reason_code)
        return _emit_block(block, started, tool=TOOL_NAME, version=None)
    if not cfg.enabled:
        block = _block("not_checked", _tool_hint(cfg), None, None, [], False, "disabled")
        return _emit_block(block, started, tool=block["tool"], version=None)
    try:
        tool, request_url = validate_grammar_config(cfg)
    except GrammarConfigError as exc:
        hint = _tool_hint(cfg)
        block = _unavailable(hint, None, None, exc.reason_code)
        return _emit_block(block, started, tool=hint, version=None)
    if not isinstance(text, str):
        block = _unavailable(tool, None, None, "misconfigured")
        return _emit_block(block, started, tool=tool, version=None)
    if len(text) > int(cfg.max_chars):
        version = TOOL_VERSION if tool == TOOL_NAME else None
        digest = TOOL_DIGEST if tool == TOOL_NAME else None
        metrics.inc("grammar_check_cap_hits_total", labels={"tool": tool, "version": version or "unknown"})
        block = _unavailable(tool, version, digest, "content_over_limit")
        return _emit_block(block, started, tool=tool, version=version)
    version = TOOL_VERSION if tool == TOOL_NAME else None
    digest = TOOL_DIGEST if tool == TOOL_NAME else None
    try:
        block = _evaluate_core(text, allowed_terms, cfg, tool, request_url)
    except TimeoutError:
        metrics.inc("grammar_check_timeouts_total", labels={"tool": tool, "version": version or "unknown"})
        block = _unavailable(tool, version, digest, "timeout")
    except ConnectionError:
        block = _unavailable(tool, version, digest, "endpoint_error")
    except ValueError:
        block = _unavailable(tool, version, digest, "invalid_response")
    except Exception:
        block = _unavailable(tool, version, digest, "unavailable")
    return _emit_block(block, started, tool=tool, version=version)


def auto_fix_grammar(text: str, *, allowed_terms: Any = None, config: Any = None) -> dict[str, Any]:
    """Return a fresh candidate with mechanical fixes applied, never mutating input.

    The caller must re-run scoring, the form gate, and verification on the
    returned candidate. This helper never sets ``passed`` or ``verified``.
    """
    started = time.monotonic()
    unchanged: dict[str, Any] = {
        "candidate": text,
        "applied_fixes": [],
        "applied_rule_ids": [],
        "changed": False,
    }
    try:
        cfg = _resolve_grammar_config(config)
    except GrammarConfigError as exc:
        block = _unavailable(TOOL_NAME, None, None, exc.reason_code)
        unchanged["grammar"] = _emit_block(block, started, tool=TOOL_NAME, version=None)
        return unchanged
    if not cfg.enabled:
        block = _block("not_checked", _tool_hint(cfg), None, None, [], False, "disabled")
        unchanged["grammar"] = _emit_block(block, started, tool=block["tool"], version=None)
        return unchanged
    try:
        tool, request_url = validate_grammar_config(cfg)
    except GrammarConfigError as exc:
        hint = _tool_hint(cfg)
        block = _unavailable(hint, None, None, exc.reason_code)
        unchanged["grammar"] = _emit_block(block, started, tool=hint, version=None)
        return unchanged
    if not cfg.autofix_enabled:
        unchanged["grammar"] = evaluate_grammar(text, allowed_terms=allowed_terms, config=cfg)
        return unchanged
    if not isinstance(text, str):
        block = _unavailable(tool, None, None, "misconfigured")
        unchanged["grammar"] = _emit_block(block, started, tool=tool, version=None)
        return unchanged
    if len(text) > int(cfg.max_chars):
        version = TOOL_VERSION if tool == TOOL_NAME else None
        digest = TOOL_DIGEST if tool == TOOL_NAME else None
        metrics.inc("grammar_check_cap_hits_total", labels={"tool": tool, "version": version or "unknown"})
        block = _unavailable(tool, version, digest, "content_over_limit")
        unchanged["grammar"] = _emit_block(block, started, tool=tool, version=version)
        return unchanged

    version = TOOL_VERSION if tool == TOOL_NAME else None
    digest = TOOL_DIGEST if tool == TOOL_NAME else None
    try:
        initial_block = _evaluate_core(text, allowed_terms, cfg, tool, request_url)
    except TimeoutError:
        metrics.inc("grammar_check_timeouts_total", labels={"tool": tool, "version": version or "unknown"})
        initial_block = _unavailable(tool, version, digest, "timeout")
    except ConnectionError:
        initial_block = _unavailable(tool, version, digest, "endpoint_error")
    except ValueError:
        initial_block = _unavailable(tool, version, digest, "invalid_response")
    except Exception:
        initial_block = _unavailable(tool, version, digest, "unavailable")
    initial_block = _emit_block(initial_block, started, tool=tool, version=version)
    unchanged["grammar"] = initial_block
    if initial_block["status"] != "checked":
        return unchanged

    current = text
    applied: list[dict[str, Any]] = []
    rule_ids: list[str] = []
    pass_block = initial_block
    for pass_no in range(1, 4):
        if pass_block.get("status") != "checked":
            break
        findings = pass_block.get("findings") or []
        chosen: list[dict[str, Any]] = []
        last_end = -1
        for finding in sorted(findings, key=lambda item: (item["start"], item["end"], item["rule_id"])):
            replacement = finding.get("replacement")
            if not isinstance(replacement, str):
                continue
            # Auto-fix is limited to the built-in mechanical spelling, grammar,
            # and punctuation rules. Sidecar suggestions stay advisory because
            # their rule semantics are not classified as mechanical here.
            if tool != TOOL_NAME or finding.get("category") not in {"spelling", "grammar", "punctuation"}:
                continue
            start, end = finding["start"], finding["end"]
            if not (0 <= start < end <= len(current)):
                continue
            if start < last_end:
                continue
            chosen.append(finding)
            last_end = end
        if not chosen:
            break
        new_text = current
        for finding in sorted(chosen, key=lambda item: item["start"], reverse=True):
            new_text = new_text[: finding["start"]] + finding["replacement"] + new_text[finding["end"]:]
        if new_text == current:
            break
        for finding in chosen:
            applied.append({
                "rule_id": finding["rule_id"],
                "start": finding["start"],
                "end": finding["end"],
                "replacement": finding["replacement"],
                "pass": pass_no,
            })
            rule_ids.append(finding["rule_id"])
        current = new_text
        if pass_no < 3:
            try:
                pass_block = _evaluate_core(current, allowed_terms, cfg, tool, request_url)
            except Exception:
                break
    unchanged["candidate"] = current
    unchanged["applied_fixes"] = applied
    unchanged["applied_rule_ids"] = sorted(set(rule_ids))
    unchanged["changed"] = current != text
    return unchanged


__all__ = [
    "GrammarConfig",
    "GrammarConfigError",
    "TOOL_DIGEST",
    "TOOL_NAME",
    "TOOL_VERSION",
    "auto_fix_grammar",
    "evaluate_grammar",
    "load_grammar_config",
    "validate_grammar_config",
]
