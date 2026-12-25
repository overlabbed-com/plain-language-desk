# scoring Specification

## Purpose

Capture the deterministic scoring contract: what a caller submits, how the service derives score, pass, band, and findings, and how batch and CLI scoring report the result.

## Requirements

### Requirement: Score requests are strict and bounded

The service SHALL accept a JSON score request containing non-blank `text` (1–200,000 characters) and optional `document_id`, `ruleset`, `bar` (1–100), `language`, `language_override`, `profile`, `audience_preset`, `protected_terms`, and `glossary`. `protected_terms` and `glossary` MUST NOT change the score. Unknown fields MUST be rejected with a 422 validation error, and `bar` SHALL default to the selected ruleset's effective bar.

#### Scenario: Unknown field is rejected
- **WHEN** a caller sends a score request containing an unknown field
- **THEN** the service returns HTTP 422 with a validation error

#### Scenario: Bar falls back to the ruleset bar
- **WHEN** a caller sends a valid score request without `bar`
- **THEN** the response reports the selected ruleset's effective bar as `bar`

#### Scenario: Oversized text is rejected
- **WHEN** `text` is 200,001 characters
- **THEN** the service returns HTTP 422 before scoring

#### Scenario: Rewrite-only terms do not change scoring
- **WHEN** a caller adds a valid protected term or glossary entry to a score request
- **THEN** the score and findings are unchanged

### Requirement: Score arithmetic and bands are deterministic

The service SHALL compute the score as 100 minus the sum of positive rule deductions, with each rule's deduction capped at 30 and the total floored at 0; zero-deduction findings MUST NOT change the score. For a scored document, `passed` MUST equal `score >= bar`. `band` SHALL be `green` at or above the larger of 90 and `bar` (capped at 100), `pass` at or above `bar` below that threshold, and `below_bar` below `bar`.

#### Scenario: A score between bar and green is a pass
- **WHEN** the score is 85 and the bar is 80
- **THEN** `passed` is true and `band` is `pass`

#### Scenario: A score at the green threshold
- **WHEN** the score is 92 and the bar is 80
- **THEN** `passed` is true and `band` is `green`

#### Scenario: A score below the bar fails
- **WHEN** the score is 79 and the bar is 80
- **THEN** `passed` is false and `band` is `below_bar`

### Requirement: Scoring counts prose and excludes non-prose regions

The service SHALL score prose and list words after masking frontmatter, fenced and inline code, tables, URLs, and comments. It SHALL return `words`, `avg_sentence_words`, and `excluded_regions`, counting and reporting only the prose that remains; excluded text MUST NOT contribute findings or deductions.

#### Scenario: Code blocks are excluded
- **WHEN** a document contains a long sentence inside a fenced code block
- **THEN** the block appears in `excluded_regions` and does not contribute words or findings

#### Scenario: Excluded text is not scored
- **WHEN** the same prose is scored with and without a code block
- **THEN** its `words` count changes only by the prose outside the block

### Requirement: Too little prose is exempt, not scored

An input with no prose sentences or fewer than the selected bundle's `exempt_below_words` prose words SHALL be returned as exempt: `score` and `passed` null, `band` equal to `exempt`, `findings` empty, and an `exempt_reason`. Shipped bundles use a threshold of 50 prose words.

#### Scenario: Code-only input is exempt
- **WHEN** text contains only fenced code and no prose
- **THEN** the response is HTTP 200 with `exempt: true`, `score: null`, `passed: null`, and `band: "exempt"`

#### Scenario: A short document is exempt
- **WHEN** the document has 49 prose words under a shipped bundle
- **THEN** the response reports exemption rather than a numeric score

### Requirement: Findings carry exact source positions and metadata

The service SHALL return every finding with `rule`, `title`, `deduction`, `severity`, `start`, `end`, `line`, `column`, `evidence`, `message`, and `citation`, plus a `suggestion` when one exists. `start` and `end` MUST be zero-based half-open offsets into the exact submitted text; `evidence` MUST equal `text[start:end]`; `line` and `column` MUST be one-based.

#### Scenario: A finding on the third line reports line 3
- **WHEN** the matching evidence spans text on the third line
- **THEN** the finding reports `line: 3` and its offsets select that exact evidence

#### Scenario: Evidence slicing round-trips
- **WHEN** a finding is returned for any input
- **THEN** slicing the original text from `start` to `end` equals the finding's `evidence`

### Requirement: The service enforces language compatibility

The service SHALL accept only `en` and `de` as supported languages; any other requested or detected language MUST return 422 `unsupported_language` even when `language_override` is true. A requested or detected language that differs from the ruleset language MUST return 422 `language_mismatch` unless `language_override` is true; `und` is allowed. The response `language` SHALL be the requested language when supplied, else the ruleset language.

#### Scenario: An unsupported language is rejected
- **WHEN** the caller requests language `fr`
- **THEN** the service returns HTTP 422 with code `unsupported_language`

#### Scenario: A mismatch requires the override
- **WHEN** German text is scored against an English-only bundle without `language_override: true`
- **THEN** the service returns HTTP 422 with code `language_mismatch`

#### Scenario: The override permits the mismatch
- **WHEN** German text is sent with `language: "de"` and `language_override: true`
- **THEN** the response is a normal score response with `language: "de"`

#### Scenario: The override does not allow an unsupported language
- **WHEN** the caller requests language `fr` with `language_override: true`
- **THEN** the service returns HTTP 422 with code `unsupported_language`

### Requirement: Score responses identify the result and its limits

The service SHALL return `request_id`, `document_id`, `ruleset`, `ruleset_id`, `ruleset_version`, `scorer_version`, `bar`, `base_bar`, `language`, `language_supported`, `conformance`, `integrity`, and `result_hash`. `result_hash` MUST be a 24-character SHA-256 prefix over the compact, sorted JSON of `score`, `passed`, `band`, `exempt`, `findings`, `ruleset`, and `bar`, after profile adjustment; it is not a signature.

#### Scenario: Result identity is stable
- **WHEN** two requests have the same scoring inputs and differ only in `request_id` or `document_id`
- **THEN** their `result_hash` values are equal

#### Scenario: Conformance states the limits
- **WHEN** a caller reads a score response
- **THEN** `conformance` names the standard, edition, mechanical rule count, excluded judgments, and the statement that the score is not certification

### Requirement: Profile-adjusted scores keep an unmodified base result

When a request selects a profile, top-level `score`, `bar`, `band`, `passed`, and `findings` SHALL report the profile-adjusted result. The response SHALL also include `base_result` with the unmodified base-ruleset result, a `profile` block naming the profile and version, and `audience_preset` when selected. Without a profile, `base_result` equals the top-level scoring fields and no profile block is added.

#### Scenario: A profile-adjusted score keeps the base result
- **WHEN** a profile changes the score or findings
- **THEN** `base_result` contains the unmodified base-ruleset result and the response names the profile

#### Scenario: No profile means no profile block
- **WHEN** a request omits `profile`
- **THEN** `base_result` equals the top-level scoring fields and no `profile` block is present

### Requirement: Batch scoring aggregates the same per-document contract

The service SHALL accept 1–50 documents by default in one `/v1/score/batch` request. `BATCH_MAX_DOCUMENTS` is clamped to 1–100 and MAY lower the limit, but the effective maximum MUST NOT exceed 50. Each document SHALL carry only `text`, `document_id`, and `language_override`, with `ruleset`, `bar`, and `language` shared. It SHALL return `items`, `count`, `scored_count`, `exempt_count`, `median`, `below_bar_count`, and up to five `worst_offenders` sorted by score then `document_id`.

#### Scenario: Exempt documents are excluded from the median
- **WHEN** a batch mixes exempt documents and scored documents
- **THEN** `median` uses only the scored documents and `exempt_count` counts the rest

#### Scenario: The batch limit is enforced
- **WHEN** a batch request exceeds the effective limit (50 by default)
- **THEN** the service returns HTTP 422 with a validation error

#### Scenario: The configured batch cap can lower the limit
- **WHEN** `BATCH_MAX_DOCUMENTS=10` and the request contains 20 documents
- **THEN** the service returns HTTP 422 with a validation error

### Requirement: The CLI score command gates files on a threshold

The `plain-language-desk score` command SHALL score files or directories (`.md`, `.markdown`, and `.txt`; explicit files may use any suffix) through the same engine. It SHALL exit 2 for a processing or argument error before considering thresholds, otherwise 1 when any scored file is below `--fail-under` (default: `bar`), and 0 otherwise. Exempt documents MUST NOT cause a failing exit code. The summary `below_bar_count` SHALL count files below `--fail-under`, not below the ruleset bar.

#### Scenario: A low-scoring file fails the gate
- **WHEN** a scored file is below `--fail-under`
- **THEN** the command exits 1 and reports the file below the threshold

#### Scenario: Exempt files do not fail the gate
- **WHEN** the only input document is exempt
- **THEN** the command exits 0 and reports the exemption

#### Scenario: A directory scan recurses
- **WHEN** the caller passes a directory containing markdown and text files
- **THEN** the command scores those files and reports a summary

#### Scenario: A processing error takes precedence
- **WHEN** one file is below the threshold and another has a language mismatch
- **THEN** the command exits 2

#### Scenario: The summary counts the gate threshold
- **WHEN** `--fail-under` is 90 and a scored file is 85
- **THEN** `below_bar_count` includes it
