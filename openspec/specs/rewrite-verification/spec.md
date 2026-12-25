# rewrite-verification Specification

## Purpose

Define the rewrite contract: bounded improvement over the original text, a deterministic preservation gate, an explicit split between form checks and meaning checks, and honest limits on what the service can claim.

## Requirements

### Requirement: Improve requests have bounded inputs and effort

The service SHALL accept `mode` (`minimal` or `full`, default `full`), `audience` up to 500 characters, `max_rounds` 1–5 (default 3), `candidates` 1–4 (default 1), `force` (boolean, default false), `ranking`, `mechanics_policy` (`advisory` or `mechanics_passed`), `document_type`, and `idempotency_key` up to 128 characters. It SHALL enforce `IMPROVE_DEADLINE` (default 90 seconds) and `IMPROVE_MAX_MODEL_CALLS` (default 8). A document already at or above its bar MUST make zero model calls.

#### Scenario: A passing document needs no rewrite
- **WHEN** the submitted document already scores at or above the bar
- **THEN** the improve response makes zero model calls and returns `complete: true`

#### Scenario: Force lets an exempt document be rewritten
- **WHEN** an exempt document is sent with `force: true`
- **THEN** the service may call the model and treat a numeric candidate under the normal scoring rules

#### Scenario: Overlong audience is rejected
- **WHEN** `audience` is 501 characters
- **THEN** the service returns HTTP 422 with a validation error

#### Scenario: Out-of-range round count is rejected
- **WHEN** `max_rounds` is 0 or 6
- **THEN** the service returns HTTP 422 with a validation error

### Requirement: Rewrite acceptance is monotonic and gate-bound

The improve loop SHALL accept a candidate only when it is changed, non-empty, at most 200,000 characters, and passes the preservation gate; with `mechanics_policy: mechanics_passed` it MUST also be grammar-clean. The highest-scoring eligible candidate wins; a higher score MUST NOT excuse a failed gate, and ranking stays advisory.

#### Scenario: A higher score cannot excuse a dropped fact
- **WHEN** a candidate scores higher but omits a number from the original
- **THEN** the candidate is rejected and does not become the final text

#### Scenario: A ranker cannot admit a rejected candidate
- **WHEN** the optional ranker prefers a candidate that fails a hard preservation check
- **THEN** the candidate remains rejected

#### Scenario: No valid improvement keeps the best text
- **WHEN** no candidate is eligible
- **THEN** the response returns the original text and its score is not reduced

#### Scenario: An unchanged candidate is a noop
- **WHEN** the model returns text identical to the current best
- **THEN** the round records a noop and does not accept it as a rewrite

### Requirement: Score comparison rules follow the path and force state

A single-pass candidate SHALL score strictly higher than the current numeric score; a forced exempt rewrite with no numeric score may accept any numeric candidate. In the chunk path, an equal-scoring candidate MAY be accepted, but the combined draft MUST beat the original.

#### Scenario: Equal chunk scores may advance the rewrite
- **WHEN** a chunk candidate scores equal to the current best
- **THEN** it may be accepted if the reassembled draft beats the original

#### Scenario: A forced exempt rewrite has no numeric score to beat
- **WHEN** an exempt input is sent with `force: true` and the model returns a candidate with a numeric score
- **THEN** the candidate is eligible without a prior score to beat

### Requirement: The preservation gate distinguishes failures from review states

The preservation gate SHALL check literals, URLs, paths, code, frontmatter, tables, headings, list items, named entities, modality and negation, protected terms, and minimal-mode unchanged sentences. It SHALL return `verified`, `needs_review`, `rejected`, `unverified`, or `not_applicable`: a hard loss becomes `rejected`, a soft difference `needs_review`, and an execution failure `unverified`. `verified` means deterministic form checks passed only — never that meaning is proved.

#### Scenario: A dropped number is a hard failure
- **WHEN** the candidate omits a number that the original contains
- **THEN** `preservation.status` is `rejected`

#### Scenario: A modal change is a hard failure
- **WHEN** the candidate changes `may` to `will`
- **THEN** `preservation.status` is `rejected`

#### Scenario: An unrelated minimal-mode edit is rejected
- **WHEN** a minimal-mode candidate rewrites a sentence that has no matching finding
- **THEN** the gate rejects the candidate

#### Scenario: A soft difference needs review
- **WHEN** a candidate adds a new heading without losing a required one
- **THEN** `preservation.status` is `needs_review`

#### Scenario: A new link target is a hard failure
- **WHEN** a candidate adds a URL that was not in the original
- **THEN** `preservation.status` is `rejected`

#### Scenario: A new number is a soft difference
- **WHEN** a candidate adds a number that was not in the original
- **THEN** `preservation.status` is `needs_review`

#### Scenario: A gate that cannot run is unverified
- **WHEN** the preservation check raises an exception
- **THEN** `preservation.status` is `unverified` and the draft MUST NOT report `passed: true`

### Requirement: Preservation failure classes decide the verdict

Hard failures that MUST return `rejected` include a missing or changed original literal, URL, path, code span or block, frontmatter, table, list item, named entity, protected term, or modality/negation count, any new URL, code span, block, or table, and fewer headings. `needs_review` covers new numbers or paths and heading renames or additions.

#### Scenario: Hard and soft classes are distinguishable
- **WHEN** a candidate drops a URL that the original had
- **THEN** the gate returns `rejected`

#### Scenario: A heading change is a soft difference
- **WHEN** a candidate renames a heading but does not lose one
- **THEN** the gate returns `needs_review`

### Requirement: Improve responses expose the verification block and false meaning claims

The `/v1/improve` response SHALL include `verification` with `contract_version` `1.0`, `form_checks` status and checks, and `semantic_equivalence`; the same `semantic_equivalence` SHALL also appear at top level. It SHALL also carry `meaning_verified: false` and `preservation.meaning_checked: false`.

#### Scenario: A form-verified rewrite does not claim meaning
- **WHEN** a rewrite passes form checks with the semantic guard off
- **THEN** `verification.form_checks.status` is `verified`, `semantic_equivalence.status` is `not_checked`, and `meaning_verified` is false

### Requirement: Verification statuses and missing or unknown versions are explicit

`form_checks.status` SHALL be `verified`, `needs_review`, `rejected`, `unverified`, or `not_applicable`; `semantic_equivalence.status` SHALL be `not_checked`, `advisory`, or `unavailable`. Missing verification means meaning not checked; an unknown contract version means unsupported. Client-supplied `verification` or `meaning_verified` fields MUST be rejected with 422.

#### Scenario: Missing verification is not verified
- **WHEN** a client reads a response that lacks `verification`
- **THEN** the client treats meaning as not checked

#### Scenario: An unknown contract version is unsupported
- **WHEN** a client reads a `verification.contract_version` other than `1.0`
- **THEN** it shows the contract as unsupported, not verified

#### Scenario: The client cannot supply a verification claim
- **WHEN** a request includes `verification` or `meaning_verified`
- **THEN** the service returns HTTP 422 with a validation error

### Requirement: Passed requires completion, score, and verified form checks

The service SHALL set `passed: true` only when the final score is at or above `bar`, `complete` is true, and form checks are `verified`. It MUST return false for an incomplete rewrite or when form checks are `needs_review`, `unverified`, or `rejected`. An exempt input without `force: true` SHALL return `passed: null`, `band: exempt`, `preservation.status: not_applicable`, and an empty form-check list.

#### Scenario: An incomplete high-scoring rewrite is not passed
- **WHEN** the best draft scores above the bar but `complete` is false
- **THEN** `passed` is false

#### Scenario: A needs-review rewrite is not passed
- **WHEN** preservation is `needs_review` even though the score meets the bar
- **THEN** `passed` is false

#### Scenario: An exempt input has no pass state
- **WHEN** the input is below the exemption threshold
- **THEN** `passed` is null and `preservation.status` is `not_applicable`

#### Scenario: Force can make an exempt input numeric
- **WHEN** an exempt input is sent with `force: true` and a model returns a qualifying candidate
- **THEN** the candidate is scored normally and can pass

### Requirement: Partial work survives a bound

The service SHALL return the best text (the original if none was accepted) with `complete: false` and a warning when a call cap ends the loop, or when a deadline or upstream failure occurs after any candidate was accepted or one was generated in the current round. A first-attempt timeout or upstream error SHALL return a typed deadline or upstream error.

#### Scenario: A late failure keeps the best draft
- **WHEN** a valid draft exists and a later round fails or reaches the deadline
- **THEN** the response includes that draft with `complete: false` and a warning

#### Scenario: An unparseable model response is a typed error
- **WHEN** the first model response cannot be parsed into text
- **THEN** the service returns a typed upstream error rather than HTTP 500

#### Scenario: A call cap returns the best text with a warning
- **WHEN** the model-call cap is reached before a candidate is accepted
- **THEN** the response returns the best text with `complete: false` and a warning

### Requirement: Large non-exempt text is rewritten in chunks

When `MAX_SINGLE_PASS_CHARS` is positive (default 12,000) and the original text is not exempt, text above the threshold MUST use block-aligned chunk rewriting. The reassembled draft MUST still be scored as a whole and beat the original.

#### Scenario: A large document is reassembled and rescored
- **WHEN** the document exceeds the single-pass threshold
- **THEN** the service rewrites in block-aligned chunks, reassembles the text, and scores the whole result before accepting it

### Requirement: The semantic guard is optional and advisory

The semantic guard SHALL be off by default and advisory. Its `semantic_equivalence` block SHALL use `not_checked`, `advisory`, or `unavailable`; only an in-bounds completed check may be `advisory`, with pair counts and coverage. It MUST NOT set `passed` true, clear a hard form failure, or set `meaning_verified` true. Timeout, cap, or endpoint failure SHALL become `unavailable`, never a pass.

#### Scenario: The guard is off by default
- **WHEN** the guard is not enabled
- **THEN** `semantic_equivalence.status` is `not_checked` and rewriting still works

#### Scenario: A flagged candidate remains a draft
- **WHEN** an advisory check flags a meaning difference
- **THEN** the flag is shown but `passed` and the preservation verdict are not changed by it

#### Scenario: An unavailable guard cannot pass a candidate
- **WHEN** the guard times out or its endpoint fails
- **THEN** `semantic_equivalence.status` is `unavailable`, not a clean result

#### Scenario: A clean summary requires full coverage
- **WHEN** zero pairs were checked or coverage is below `SEMANTIC_MIN_COVERAGE`
- **THEN** the guard does not report a clean summary

### Requirement: The grammar pass is separate and policy-controlled

The grammar pass SHALL be off by default and use local deterministic rules or a local/in-cluster LanguageTool sidecar; public endpoints are rejected. It SHALL report `checked`, `not_checked`, or `unavailable` plus findings with offsets. Outside the opt-in auto-fix path, the default `advisory` mechanics policy MUST NOT change the score, bar, band, or `passed`; under `mechanics_passed`, a non-clean result MUST prevent `passed: true`.

#### Scenario: Grammar findings do not change the plain-language score
- **WHEN** the optional grammar pass finds an error in a document that otherwise has a plain-language score
- **THEN** the score, band, and default `passed` value are unchanged

#### Scenario: The mechanics policy can block a pass
- **WHEN** `mechanics_policy` is `mechanics_passed` and grammar is unavailable or has findings
- **THEN** `passed` is false or null, never true

#### Scenario: Code and URLs are outside the grammar pass
- **WHEN** the only candidate errors are inside code spans, code blocks, or URLs
- **THEN** the pass does not report them as grammar findings

### Requirement: Grammar auto-fix is a new gated candidate

When `GRAMMAR_AUTOFIX_ENABLED=1` and grammar is enabled, a repaired draft SHALL enter scoring and preservation as a new candidate and MUST NOT inherit a previous pass state or mutate the source in place. A round record for a candidate that passes the gate after auto-fix SHALL carry `auto_fix_applied` with applied rule IDs and fixes.

#### Scenario: A repaired draft must pass again
- **WHEN** the grammar auto-fix repairs a draft
- **THEN** the repaired draft is rescored and rechecked before it can be accepted

#### Scenario: The repair is recorded
- **WHEN** an auto-fixed candidate passes the gate
- **THEN** its round record contains `auto_fix_applied` with the rule IDs and fixes

### Requirement: Provenance and bounded idempotency reveal how a draft was made

The response SHALL identify the ruleset and scorer version, mode, language, model, model calls, ranking state, elapsed time, usage, prompt hash, and cache status. An in-process, per-worker cache (default 64 entries, not shared or durable) SHALL be used only when `IMPROVE_CACHE_ENABLED=1` and an `idempotency_key` is supplied; a hit MUST reuse the prior response without model calls, update request identity, set `provenance.cache_hit: true`, and expire after the TTL (default 300 seconds).

#### Scenario: A cache hit performs no model calls
- **WHEN** the cache is enabled and the same idempotency key and inputs are submitted again
- **THEN** the service returns the cached body with `provenance.cache_hit: true` and makes no model call

#### Scenario: Provenance names the run
- **WHEN** any rewrite response is returned
- **THEN** its provenance names the model, ruleset, prompt hash, elapsed time, usage, and call count

#### Scenario: A cache key includes the request fingerprint
- **WHEN** the same idempotency key is used with different input
- **THEN** the prior cached response is not reused for the new input
