# Tasks

## 1. Advisory rule engine and rule pack

- [x] 1.1 Add a deterministic advisory module with the exact 16 rules and metadata, `editorial-register` pack id, `1.0.0` version, and the required notice. Verify a test enumerates exactly the 16 `rule` identifiers in the spec.
- [x] 1.2 Build a same-length search copy from the parsed text and the shared quote spans so excluded regions, direct quotations, code, tables and front matter are blank. Match against that copy, map back to original code-point offsets, one-based line and column, and sort by start then rule. Verify with Unicode, heading and list cases plus a quotation and code control.
- [x] 1.3 Add one positive and one benign fixture for every rule; verify each positive yields its rule and every benign fixture stays quiet. Verify duplicate rule-span pairs collapse and repeated runs are identical.
- [x] 1.4 Run the 16-rule pack against the frozen 32-document test control and the 88 pre-test source documents. Verify zero findings; record the counts and the prior screening result in the advisory documentation. Do not change the rule list if a hit appears.
- [x] 1.5 Add `docs/EDITORIAL-ADVISORY.md`, `docs/ATTRIBUTION.md`, and the changelog entry. Verify the docs name the two MIT sources, list all 16 rules, the 245,977-word control result, the unknown-recall limit, and the no-authorship notice.

## 2. Opt-in request and response

- [x] 2.1 Add `editorial_advisory: bool = False` to the single-score request and both MCP tool signatures, inherited by improve. Verify HTTP and MCP both accept it, the default is false, and no advisory block appears then.
- [x] 2.2 Add the top-level `editorial_advisory` block only when requested: `status`, `advisory: true`, `rule_pack`, `rule_pack_version`, `notice`, and sorted `findings` with the span contract. On score it describes the submitted text; on improve it describes the final `text` returned. Verify both paths with positive and empty cases.
- [x] 2.3 Return `not_applicable`, `reason_code: language_unsupported` and an empty findings list for non-English input; verify a German request is never marked checked. Verify `status: checked` for English.
- [x] 2.4 Add the flag to the improve idempotency fingerprint. Verify a cached unflagged request cannot serve a flagged request and vice versa.
- [x] 2.5 Document the request field, block shape and improve/score difference in the README and API docs. Verify the docs say the finding is not an authorship claim and the block is absent by default.

## 3. Non-gating invariants

- [x] 3.1 Assert that toggling the flag leaves `score`, `passed`, `band`, `findings`, `mechanics_passed`, `result_hash`, `preservation` and `verification` equal, and that the advisory block is not added to `findings`, `verification.form_checks.checks`, preservation or round trace. Verify with score and improve contract tests.
- [x] 3.2 Verify an advisory match does not reject an otherwise valid candidate or change its round outcome, score or `passed`, and a clean advisory cannot pass a failing document.
- [x] 3.3 Verify the check is deterministic, local, makes zero model calls, and works on `/v1/score` with no model configured. Verify two identical requests return equal advisory blocks.

## 4. Integration checks

- [x] 4.1 Add an HTTP and MCP parity test for the optional block and the error-free default. Verify both transports return the same advisory findings for the same text.
- [x] 4.2 Run the full test suite and the replay evaluation. Verify all pass with the scoring goldens unchanged and no new gate failures.
- [x] 4.3 Run `openspec validate add-editorial-register-advisory --strict`. Verify the change is valid and read the accepted result back.
- [x] 4.4 Exercise a real `/v1/score` request with the flag on and off and an `/v1/improve` response with the flag on. Verify the block is present only when asked, offsets index the described text, and every existing field is unchanged relative to the off request.

## Workflow follow-up

- Archive this change after review and implementation.
