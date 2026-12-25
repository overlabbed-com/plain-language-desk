# Design

## Context

- Plain-Language Desk has a standards-based score and, on improve, optional
  semantic and grammar blocks. A grammar finding participates in
  `mechanics_passed` (zero findings means passed), so an editorial check
  cannot live in that block.
- The 2026-12-25 review identified a possible opt-in advisory. A bounded
  investigation then tested deterministic candidates against negative
  controls. All sets contain source documents with `mutation_type` unset.
  - PLD dev + calibration: 88 documents, 113,169 words.
  - PLD held-out test: 32 documents, 25,759 words. The rule set was frozen
    before this scan and was not changed after it.
  - Humanist's public 24-document human-prose corpus: 107,049 words.
  - Result for the frozen 16-rule set: 0 matches in 245,977 words.
- The first 20-rule draft had 3 hits in the pre-test set and 2 in the
  Humanist corpus. The `sayings`, `shallow_ing` and `stacked_qualifiers`
  families were dropped after those hits, along with a duplicate rule. This
  shows the set was screened, not assumed clean.
- On Humanizer's 26 illustrative “before” examples the set fires on 8; it
  fires on 0 of its 26 “after” examples. Those examples are teaching
  material, not an independent labelled AI-text corpus. Recall is unknown.
- The score already has quote-span helpers after the related quotation
  identity change. The parser exposes the text regions that may be searched.

## Goals / Non-Goals

**Goals:**

- Add an explicit opt-in review for formulaic wording that the standard
  score does not cover.
- Return findings with exact source spans and a plain explanation.
- Keep the advisory out of every score, band, gate and pass/fail decision.
- Ship a small, versioned, deterministic rule pack with measured negative
  controls and honest limits.

**Non-Goals:**

- Detecting AI authorship, proving that a machine wrote text, or claiming
  that a clean result means a person wrote it.
- Judging tone, clarity, correctness or whether a phrase is inappropriate
  for the document. This is one more hint for a reviewer.
- Adding an automatic rewrite, a new endpoint per rule, a model call or a
  new service dependency.
- Repeating the score rules for passive voice or other standard findings.
- Typography or emphasis rules (dashes, curly quotes, bold) that the public
  troubleshooting corpus showed are weak signals.
- Replacing the standards score, the grammar check or the semantic guard.

## Decisions

### 1. A per-request opt-in, not a new service setting

Add `editorial_advisory: bool = False` to `ScoreInput`; `ImproveInput`
inherits it. Add the same optional argument to the MCP `score_prose` and
`improve_prose` tools. When false or absent, no block is returned and every
existing response field stays as it is. This is the least surprising
meaning of opt-in for a caller and keeps the default response unchanged.

For `/v1/score`, the block describes the submitted text. For `/v1/improve`,
it describes the final `text` returned by the request. Single score requests
are covered; the batch score payload does not change in this version.

The improve idempotency fingerprint must include the flag. Without that, a
cached response from an unflagged request could be served to a flagged one.
The score `result_hash` is over scoring fields; the advisory block must not
enter it.

### 2. A separate top-level block, never a finding or verification check

Return one top-level `editorial_advisory` object only when requested:

- `status`: `checked`, or `not_applicable` for an unsupported language.
- `reason_code`: present for `not_applicable` (`language_unsupported`).
- `advisory`: true.
- `rule_pack`: `editorial-register`; `rule_pack_version`: `1.0.0`.
- `notice`: “These findings point to possible formulaic wording. They do not
  show who or what wrote the text.”
- `findings`: an array sorted by `start` then rule.

Each finding has `rule`, `title`, `message`, `start`, `end`, `line`,
`column` and `evidence`. `start` and `end` are Unicode code-point offsets into
the text the block describes. `text[start:end]` is exactly `evidence`; line
and column are one-based. The message explains the phrase in plain language.
Do not add a `severity`, a score, a deduction, or a "confidence" figure: none
is calibrated.

This block is not added to `findings`, `verification.form_checks.checks`,
`preservation`, `mechanics_passed` or any round trace. An advisory result
cannot reject a rewrite or alter `passed`. Existing scores, preservation
checks and verification fields must be identical with the flag on and off.
The change is additive when the flag is off.

### 3. Match a same-length search copy of the parsed text

Do not run expressions against the raw document. Build a search copy that is
the same length as the submitted text: blank out all parser-excluded regions
(front matter, fenced code, tables, headings' syntax and the other regions
the parser already records) and blank out every accurately matched double
quotation using the shared quote-span helper. A space replacement keeps
every offset identical to the original text.

Run the compiled patterns over this copy, then take `evidence` from the
original text using the matched offsets. Retain findings for prose and
headings/list text that the parser exposes, never for excluded regions. This
reuses the score's definition of what counts as prose and prevents a quoted
source or code sample from tripping a rule.

Where rules overlap, return one finding per rule and source span, in sorted
order. The same input must produce the same list. The check is local and
synchronous; it has no inference client, network call or new store. Keep
running on `/v1/score` even when no model is configured.

### 4. The first pack is exactly the 16 rules that passed the screen

| Rule | Probe id | Catches |
| --- | --- | --- |
| `assistant-residue` | `chatbot_residue` | Greetings, flattery, offers and sign-offs from assistant text |
| `knowledge-limit-disclaimer` | `knowledge_cutoff` | Training-cutoff or no-web-access statements |
| `stock-ai-phrasing` | `ai_vocab_strong` | Anchored stock phrases such as “delve” or “tapestry” clichés |
| `staged-opener` | `staged_opener` | “Let’s dive in”, “here’s the thing”, “without further ado” |
| `dramatic-closer` | `dramatic_closer` | “That’s the real win”, “let that sink in” |
| `borrowed-authority` | `borrowed_authority` | Bare “experts say”, “studies show”, “industry reports” |
| `inflated-significance` | `stakes_inflation` | “Marks a pivotal moment”, “change everything”, “game-changer” |
| `sales-language` | `sales_language` | “Breathtaking”, “nestled in the heart of”, “world-class” |
| `arguing-with-no-one` | `arguing_with_no_one` | “I’m not saying…”, “some might say…”, “don’t get me wrong” |
| `fake-candid-opener` | `fake_candid` | “To be honest…”, a standalone “Honestly?” |
| `not-x-not-y-fragment` | `not_x_not_y` | “Not X. Not Y. Just Z.” fragments |
| `drama-question` | `drama_question` | “The result?”, “The kicker?”, “The catch?” |
| `worth-noting-filler` | `worth_noting` | “It’s worth noting”, “Importantly,”, “Interestingly,” |
| `kicker-suspense` | `kicker` | “Here’s the kicker”, “here’s where it gets interesting” |
| `imagine-a-world` | `imagine_world` | “Imagine a world where…”, “in that world,” |
| `truth-is-simple-assertion` | `truth_is_simple` | “The truth is simple”, “the data are clear” |

The exact candidate expressions from the screen are recorded in Appendix A.
Use them as the starting point, add a positive and a benign fixture for each
rule, and adjust a pattern only with a new screen result. The noisy families
were not included: em dashes, curly quotes, bold and passive voice. Humanizer's
“not X but Y” rule was also dropped: Humanist's human-prose sweep found
standard correlative uses. Keep the pack small rather than adding another
weak signal.

### 5. Language coverage is declared, not guessed

Run the pack for English only. Use the language that the request validator
already resolved (`en`/`de`). If it is not `en`, return:
`status: not_applicable`, `reason_code: language_unsupported`, an empty
`findings` list, and the same notice, rule pack and version. Do not return
`checked` for a language the rule pack cannot read.

### 6. Attribution is part of the rule data

The wording and pattern ideas draw on Humanizer (MIT, Siqi Chen, v5.0.2) and
the Humanist evaluation project (MIT, Ryan Lenk). Add a `docs/ATTRIBUTION.md`
with the copyright notices and MIT text, and name the sources in
`docs/EDITORIAL-ADVISORY.md`. The rule pack version changes when its rule
set changes; the version is visible in the response. Do not copy their
claims of accuracy into our documentation; report only our measured
controls and limits.

### 7. Prove the gates are untouched

Add contract tests that compare every existing response field with the flag
off and on: `score`, `passed`, `band`, `findings`, `mechanics_passed`,
`result_hash`, `preservation`, and `verification`. Add a round test proving
an advisory match does not reject an otherwise valid candidate. Add tests
for span equality, sorted order, quotes/code exclusions, unsupported
language, repeated-request equality, no model calls, MCP parity and the
flag's presence in the improve cache key. Re-run the frozen 32-document test
control after the implementation; a new hit is a failure, not a prompt to
silently change the list. Record the result rather than claiming accuracy.

## Risks / Trade-offs

- [A common phrase gets flagged in good writing] → The block is off by
  default, never affects a gate, and uses a notice that says “possible”.
  Keep the negative-control tests and do not add a rule without the same
  screen.
- [The data has no labelled AI-generated positives, so recall is unknown] →
  Do not call the result detection; document the gap and keep it advisory.
  The 8/26 Humanizer example result is a sanity check, not a benchmark.
- [A zero-hit negative control is mistaken for proof] → Say plainly that it
  shows these rules missed this sample, not that they are generally clean.
  Retain the per-set counts and dates in the docs.
- [A quote or code sample is flagged] → Match a same-length search copy made
  from the parsed text and quote spans. Test both.
- [The feature leaks into `mechanics_passed`] → Keep it in a separate block
  and assert all existing fields are equal in tests.
- [A cached or reused response hides or invents the block] → Include the
  flag in the improve fingerprint and test the two flag states.
- [Rule text copied from MIT projects without notice] → Add the attribution
  file and source names with the initial pack.
- [The field name implies authorship] → Use `editorial_advisory`, not AI
  detector terminology; keep the notice required in every block.

## Migration Plan

This is additive. Requests that omit the flag keep their current responses
and scores. When the flag is true, only the new top-level object appears.
There is no database or persisted data. To deploy, release the new module,
request field and docs together; roll back by reverting that release. Do not
change ruleset signatures, scoring thresholds or eval labels. Update the
API documentation and changelog, including that a finding is not an AI
authorship claim.

## Appendix A — frozen candidate expressions

These are the candidate source-level patterns from the investigation. They
are starting points to test, not a substitute for the fixtures above.

```text
assistant-residue: (?i)\b(?:great question|you(?:'re| are) absolutely right|i hope this helps|hope this helps|i(?:'d| would) be happy to help|let me know if you(?:'d| would) like|would you like me to|i(?:'m| am) just an ai|as an ai language model)\b
knowledge-limit-disclaimer: (?i)\b(?:as of my (?:last )?(?:knowledge|training)|knowledge cutoff|training cutoff|i (?:don't|do not) have access to (?:real-time|the internet|current)|i cannot browse|my training data)\b
stock-ai-phrasing: (?i)\bdelv(?:e|es|ed|ing)\b|\b(?:rich|complex|intricate|vibrant|broader) tapestry\b|\b(?:a|is a|stands as a) testament to\b|\bin today'?s fast[- ]paced\b|\bever[- ](?:evolving|changing|growing) landscape\b|\bnavigat(?:e|es|ing) the (?:complex|complexities|ever)\b|\bat the end of the day,\b
staged-opener: (?i)\b(?:here(?:'s| is) what you need to know|here(?:'s| is) the thing|let(?:'s| us) (?:dive in|dive deeper|unpack this|break this down)|in today(?:'s| is) fast[- ]paced|without further ado)\b
dramatic-closer: (?i)\b(?:that(?:'s| is) the real (?:win|point|lesson)|let that sink in|that(?:'s| is) the kind of (?:change|thing)|this matters because)\b
borrowed-authority: (?i)\b(?:experts (?:argue|say|agree|suggest)|industry reports?|observers (?:have )?(?:cited|note[d]?)|studies (?:show|suggest|indicate)|research shows)\b
inflated-significance: (?i)\b(?:fundamentally (?:reshape|transform|change)|define the next era|change everything|marks? a pivotal moment|a game[- ]changer)\b
sales-language: (?i)\b(?:breathtaking|nestled in the heart of|must-visit|unmatched (?:guest )?experience|world-class|unparalleled)\b
arguing-with-no-one: (?i)\b(?:i(?:'m| am) not saying|don'?t get me wrong|some might say|a tempting approach would be|one could argue)\b
fake-candid-opener: (?i)\bto be honest\b|\bI'll be honest\b|\bthe honest answer is\b|(?:^|[.!?]\s+)Honestly\?
not-x-not-y-fragment: (?i)\bNot [^.?!\n]{1,40}\. Not [^.?!\n]{1,40}\.\s*(?:Just|It's|A|An)\b
drama-question: (?i)\bThe (?:result|kicker|catch|problem|truth|worst part|best part|scary part|crazy part)\?
worth-noting-filler: (?i)\b(it'?s worth noting|it bears mentioning)\b|(?:^|\. )(Importantly|Interestingly|Notably),
kicker-suspense: (?i)\bhere'?s the (?:kicker|deal)\b|\bhere'?s the thing\b|\bhere'?s (?:where it gets interesting|what most people miss)\b
imagine-a-world: (?i)\bimagine a world where\b|\bin that world,\b
truth-is-simple-assertion: (?i)\bthe (?:reality|truth|answer) is simple\b|\bhistory is (?:clear|unambiguous)\b|\bthe (?:metrics|examples|data) are clear\b
```
