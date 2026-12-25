# Proposal

## Why

Plain-Language Desk scores a document against a standard. It does not point
out formulaic or assistant-style wording that falls outside those rules:
phrases such as “Great question!”, “As of my knowledge cutoff”, “let’s dive
in” or “it’s worth noting”. Reviewers asked for help seeing that pattern
without turning a taste judgement into a compliance score.

A bounded investigation produced a small head start. A frozen set of 16
deterministic rules made no matches in 245,977 words of negative control
text: 88 pre-test PLD source documents, the 32-document held-out test split,
and a separate 24-document human-prose corpus. The set fired on 8 of the 26
illustrative Humanizer “before” examples and none of the 26 “after”
examples. A first screening removed three noisy rule families after they hit
113,169 words of authoritative PLD prose. The investigation had no labelled
AI-generated positive set, so recall is unknown. This is a head start, not
a detector.

This change adds an opt-in, deterministic, non-scoring editorial advisory.
It names the possible pattern, not the author. It does not change the
standard score and does not call a model.

## What Changes

- Add an optional `editorial_advisory` boolean to the score and improve
  requests on both HTTP and MCP. The default is false.
- When requested for English text, return one top-level
  `editorial_advisory` block with span-level findings from a versioned
  16-rule pack. Findings include the matched text, location and a short
  explanation.
- State in the block and documentation that a finding suggests a formulaic
  expression and does not show who or what wrote the text.
- Keep the advisory out of `score`, `passed`, `band`, `findings`,
  `mechanics_passed`, `result_hash` and every gate. A finding cannot fail a
  document; absence of a finding cannot pass it.
- Return `not_applicable` for a language the rule pack does not cover. Do not
  match quotations, inline code, fenced code, tables or front matter.
- Add the 16-rule pack, its source attribution, unit and contract tests, and
  docs. Do not add the noisy Humanizer families (dashes, curly quotes, bold
  or passive voice) to it.

## Capabilities

### New Capabilities

- `editorial-advisory`: An opt-in non-scoring review of formulaic writing,
  with a versioned rule pack, span-level findings and no authorship claim.

### Modified Capabilities

None. No capability specs exist yet.

## Impact

- Request and response models, HTTP and MCP surfaces, and the score/improve
  response paths.
- A new deterministic advisory module and 16-rule pack; no new dependency and
  no model call.
- Documentation, attribution and tests.
- When the option is absent or false, responses and scores are unchanged.
  When it is true, all existing scoring, preservation and verification fields
  keep their current values.
