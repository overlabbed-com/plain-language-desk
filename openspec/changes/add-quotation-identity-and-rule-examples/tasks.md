# Tasks

## 1. Quote-span extraction

- [x] 1.1 Add one quote-span extractor for complete straight and curly double-quoted spans in parsed prose blocks, returning source offsets, inner text, and delimiters. Verify with unit tests for straight quotes, curly quotes, apostrophes, unmatched quotes, a quotation containing a full stop, and code-region exclusion.
- [x] 1.2 Use the extractor for the matched spans in `mask_quotes` while preserving its current unmatched-quote fallback. Verify the scoring goldens and parity tests are unchanged and a focused test covers the fallback.

## 2. Quotation identity in preservation

- [x] 2.1 Add the `quotations` check to `check_preservation` using the shared extractor: compare whitespace-normalised inner text as a multiset, reject a changed quotation, mark a removed quotation or a delimiter-only change as `needs_review`, and add the matching `found`/`retained` counts. Verify with tests for changed wording, whitespace equality, a quoted number still caught as `numbers_units`, removal, and a delimiter-only change.
- [x] 2.2 Add benign controls and an end-to-end test. Verify apostrophes, unmatched quotation marks, inline code and fenced code do not create a `quotations` finding, and a fake-model `/v1/improve` candidate that changes a quotation is rejected with `passed=false`.
- [x] 2.3 Update the README, `docs/THREAT-MODEL.md`, and the changelog to name the `quotations` check. Verify the documented check list matches the response and that no text still claims the old set of checks is complete.

## 3. Prompt provenance

- [x] 3.1 Move runtime instruction assembly into a shared helper and compute the reported prompt hash from the complete instruction actually sent. Verify with tests that both rewrite modes for every shipped ruleset keep the data-boundary guard and that the hash covers the guard.
- [x] 3.2 Record the R-35 live evaluation for the prompt change on the frozen slice, including model and prompt hashes. Verify the record meets the existing pairing and threshold rules; if it fails or is missing, drop the prompt sentence and keep the deterministic gate. The live runner returned `live_mode_unavailable` (exit 2), so the prompt sentence was dropped.
- [x] 3.3 Update the API documentation and changelog to say that `prompt_hash` now covers the full instruction, including the data-boundary guard. Verify the field name and format stay unchanged.

## 4. Rule catalog examples

- [x] 4.1 Add non-empty violation and fix examples, plus an optional keep example where a false positive is common, to every FAA and ISO rule entry. Verify every entry in those catalogs has the required fields.
- [x] 4.2 Add the same examples for every ASD-STE100 and DIN 8581 rule entry in the catalog's language. Verify every entry in those catalogs has the required fields.
- [x] 4.3 Add catalog validation when a shipped ruleset loads so a missing, empty, or wrongly typed required example fails and names the rule. Verify with tests that each required field is checked and that a valid catalog loads.
- [x] 4.4 Update the README and API documentation for the `examples` field, including the optional `keep` control. Verify the documented shape matches the response of all four rulesets.

## 5. Integration checks

- [x] 5.1 Run the full test suite, `openspec validate add-quotation-identity-and-rule-examples --strict`, and the replay evaluation. Verify all pass, the scoring goldens are unchanged, and no critical false-pass or score regression appears.
- [x] 5.2 Check a real `/v1/improve` response for the new check, catalog examples, and the wider prompt hash while `verification.contract_version` stays `1.0`. Verify the fields are additive and the existing verification meaning is unchanged.

## Workflow follow-up

- Archive this change after review and implementation.
