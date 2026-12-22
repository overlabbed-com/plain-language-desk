# Changelog

## Unreleased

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
