# evaluation Specification

## Purpose

Define how the repository measures scoring and rewrite quality without silently weakening trust: the rights-bound public corpus, the offline replay gate, its pre-registered thresholds, and the explicit refusal of live evaluation.

## Requirements

### Requirement: The evaluation corpus is rights-bound and hash-pinned

The repository SHALL carry a versioned public evaluation corpus under `evals/corpus/` with a manifest, attributions, labels, splits, hashes, and a datasheet. It SHALL accept only `snapshot` and `link_only` as rights tiers and reject an `excluded` entry; gated metrics may use only derivative-rights snapshots. It SHALL record each item's source, version, licence, attribution, hash, split, and authority role.

#### Scenario: A link-only item is excluded from gated metrics
- **WHEN** a corpus item has the `link_only` rights tier
- **THEN** it is marked `not_assessed`, is excluded from gated metrics, and carries no committed quote or label verdict

#### Scenario: A missing licence fails validation
- **WHEN** a manifest entry has no licence or attribution where one is required
- **THEN** validation fails and replay exits non-zero

#### Scenario: A changed snapshot hash is detected
- **WHEN** a snapshot's bytes change without a new manifest entry
- **THEN** the replay run fails closed

#### Scenario: An excluded entry is rejected
- **WHEN** a manifest record is marked as an excluded rights tier
- **THEN** validation rejects it and it never contributes to a metric

### Requirement: Corpus labels disclose their rater status

Label files SHALL record rater count and adjudication status. Records marked `human_raters: false` MUST NOT be described as human-adjudicated authority; they SHALL remain visibly agent-assisted seed labels.

#### Scenario: Seed labels are not called human authority
- **WHEN** a label file records `human_raters: false`
- **THEN** the report describes it as agent-assisted seed labels, not human-adjudicated labels

### Requirement: Replay is offline, deterministic, and fail-closed

The `plain-language-desk eval` command SHALL default to `replay`, use no network or model calls, validate the manifest, hashes, licences, labels, rubrics, test freeze, and canaries, compare the checked-out scorer with a pinned reference, and write deterministic JSON and Markdown reports. Any validation, canary, or gate failure MUST exit non-zero. `--mode live` MUST exit 2 with `live_mode_unavailable` instead of contacting a model.

#### Scenario: Repeated replay is byte-identical
- **WHEN** replay runs twice on the same commit and inputs
- **THEN** its JSON report is byte-identical

#### Scenario: A missing hash fails the run
- **WHEN** a required manifest or label hash is missing or mismatched
- **THEN** replay exits non-zero and reports the failure

#### Scenario: Live mode refuses to run
- **WHEN** a caller passes `--mode live`
- **THEN** the command exits 2 with code `live_mode_unavailable` and makes no model call

### Requirement: Gate thresholds are pre-registered and isolated

Gate thresholds SHALL live in `evals/thresholds.json` with a schema version, named owner, derivation rationale, floors, ceilings, slices, and stopping rules. A change to thresholds or a baseline MUST land separately from a change to code, scorer, prompt, rubric, or model. A slice with fewer than 20 assessed test items SHALL report `inconclusive: no promotion`.

#### Scenario: Thresholds change with code is rejected
- **WHEN** a pull request changes gate thresholds together with scorer or prompt code
- **THEN** the change-policy check rejects it

#### Scenario: A small slice cannot promote
- **WHEN** a gated slice has 19 assessed test items
- **THEN** the report says `inconclusive: no promotion`

#### Scenario: Thresholds need an owner and rationale
- **WHEN** thresholds lack a named owner or derivation rationale
- **THEN** evaluation validation fails

### Requirement: Evaluation reports preserve provenance and denominators

A replay report SHALL record product and scorer versions, the git commit, ruleset and prompt hashes, corpus manifest and freeze hashes, the reference commit, and a deterministic timestamp. Every summary row MUST include its numerator, denominator, rate or mean, and interval, and the report MUST retain per-item results.

#### Scenario: A report row is auditable
- **WHEN** a reader inspects a summary metric
- **THEN** its numerator, denominator, value, and interval are shown

#### Scenario: Provenance names the exact inputs
- **WHEN** a replay report is written
- **THEN** it records the commit, ruleset, prompt hash, manifest hash, freeze hash, and reference commit
