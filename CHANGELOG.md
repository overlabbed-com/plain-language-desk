# Changelog

## Unreleased

### Editorial-register advisory

- Added an opt-in `editorial_advisory` request flag for `/v1/score`,
  `/v1/improve`, and the `score_prose` and `improve_prose` MCP tools. It
  returns a separate top-level block with span-level findings from the
  frozen 16-rule `editorial-register` pack, version `1.0.0`.
- The block is deterministic and English-only. It never contributes to the
  score, findings, verification, preservation, `mechanics_passed`,
  `result_hash`, or any pass/fail decision. It is absent unless requested.
- Added the advisory guide, MIT attribution, rule tests, negative-control
  checks, HTTP/MCP parity tests and improve cache-identity coverage.

### Quotation identity and rule examples

- Preservation now checks quotation identity. A candidate that changes the
  words of a clearly matched direct quotation is rejected and records a
  `quotations` drop; a removed quotation or a delimiter-only change marks
  the draft `needs_review`. The check uses the same quote spans as the
  scoring mask and ignores apostrophes, unmatched marks, inline code and
  fenced code.
- Rule catalog entries now carry violation and fix examples, with an
  optional `keep` example for a common legitimate use.
- `provenance.prompt_hash` now hashes the complete instruction actually sent,
  including the shared data-boundary guard. The field name and 16-character
  format are unchanged. No quotation instruction was added to the prompt:
  the recorded R-35 live evaluation it would require is not available here.

### Verification contract (R-29)

- `POST /v1/improve` now returns `verification` with `contract_version: "1.0"`,
  `form_checks`, `semantic_equivalence`, and `meaning_verified: false`. It also
  returns top-level `semantic_equivalence`.
- `preservation.status="verified"` changes meaning from an ambiguous
  "verified rewrite" to "deterministic form checks passed". A parallel
  `preservation.meaning_checked` field stays false unless a later calibrated
  check sets it. Both fields remain for at least one minor release.
- Exempt rewrites now return `preservation.status="not_applicable"` and
  `verification.form_checks.status="not_applicable"` instead of `verified`
  with an empty check list.
- Requests that try to supply `verification` or `meaning_verified` are
  rejected with `validation_error`.
- Browser desk: real word-level diff with labelled `<del>` and `<ins>` spans,
  finding-to-source focus, keyboard-accessible review, pack import/export as
  untrusted browser-local data, profile and audience preset selectors, and
  visible model, rounds, time, and token metadata.

### Evaluation and profiles (R-30 through R-35)

- Added versioned domain profiles and audience presets, public evaluation
  corpus and offline evaluation runner, advisory semantic guard, local
  grammar and terminology pass, bounded multi-candidate rewrite ranking, and
  the corresponding tests and documentation.
