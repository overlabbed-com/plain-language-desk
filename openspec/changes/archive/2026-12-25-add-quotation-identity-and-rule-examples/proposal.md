# Proposal

## Why

A candidate rewrite can change the words of a direct quotation and still
return `preservation.status: "verified"`. `check_preservation` has no
quotation-identity check: a saved probe changed a quoted sentence from
“fire started in the kitchen” to “blaze began in the kitchen” and got
`verified` with no warnings. A direct quotation is someone else's exact
words; a style rewrite must not silently change it.

The same review found a contract gap: R-03 requires the rule catalog to
return examples of violation and fix, but the 12 FAA rule entries return
none. This proposal closes both deterministic gaps before any new
editorial feature is considered.

## What Changes

- Add a quotation-identity check to preservation. Extract quote spans once
  and use that extraction for both scoring and preservation.
- Reject a candidate that changes the inner text of a clearly matched
  quotation. Treat deletion or a delimiter-only change as `needs_review`.
  Ignore ambiguous or unmatched quote marks so apostrophes do not create
  false positives.
- Make the reported prompt hash cover the full runtime instruction, including
  the existing data-boundary guard, without editing signed prompt files.
- Add `examples` to each rule in the catalog: a violation and a fix. Include
  a no-change control where a common false positive exists.
- Add tests for changed quotes, quoted numbers and modal verbs, quote
  deletion, delimiter changes, ambiguous apostrophes, and missing examples.

R-35 requires a recorded live evaluation for a default prompt change. This
environment has no live evaluator or blinded human acceptance pairs;
`eval --mode live` returns `live_mode_unavailable`. The design's fallback
therefore applies: do not add a quotation instruction to the prompt. The
deterministic gate carries the guarantee.

## Capabilities

### New Capabilities

- `prose-preservation`: Enforce quotation identity when a rewrite is
  assessed for preservation.
- `rule-catalog`: Expose the metadata for each rule, including an example
  of a violation and its fix.

### Modified Capabilities

None. No capability specs exist yet.

## Impact

- `src/plain_language_desk/preservation.py` — new check and report entries.
- `src/plain_language_desk/scoring_engine.py` — shared quote-span extraction
  and rule examples.
- Prompt provenance — the reported hash now covers the complete runtime
  instruction, including the existing data-boundary guard. Signed ruleset
  prompts are unchanged, and no quotation prompt instruction is added.
- Tests and API documentation — new cases for preservation and the catalog
  response.
- No change to the score, bar, or band. A candidate that alters a direct
  quotation may now be rejected by the existing gate.
