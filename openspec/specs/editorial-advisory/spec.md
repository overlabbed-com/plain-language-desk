# editorial-advisory Specification

## Purpose

Defines a deterministic, opt-in editorial-register advisory for
Plain-Language Desk. It points at possible formulaic wording without scoring
it or claiming who wrote the text.

## Requirements

### Requirement: The advisory is opt-in on both transports

A score or improve request MUST accept an `editorial_advisory` boolean that
defaults to false. When it is false or absent, the response MUST NOT include
an editorial advisory block and MUST keep the existing fields unchanged.
Both HTTP and MCP expose the same option.

#### Scenario: Default stays off

- **WHEN** a caller omits `editorial_advisory`
- **THEN** the response has no `editorial_advisory` field

#### Scenario: HTTP and MCP agree

- **WHEN** the same English text is submitted over HTTP and MCP with `editorial_advisory: true`
- **THEN** both responses carry the same advisory findings

### Requirement: Advisory findings never affect a gate or a score

The check MUST NOT contribute to scoring, preservation, verification, or any
pass/fail decision. Setting `editorial_advisory` true MUST leave `score`,
`passed`, `band`, `findings`, `mechanics_passed`, `result_hash`, `preservation`
and `verification` unchanged. A finding cannot fail a document and no finding
cannot pass it.

#### Scenario: Scores match with and without the option

- **WHEN** the same text is scored with `editorial_advisory` false and true
- **THEN** all existing score, band, finding, preservation and verification fields are equal

#### Scenario: An advisory finding cannot reject a candidate

- **WHEN** a rewrite candidate is otherwise valid and an editorial rule matches its text
- **THEN** the round outcome, score and `passed` value are the same as with the option off

### Requirement: The response block has a span contract

When requested, the top-level `editorial_advisory` object MUST contain
`status`, `advisory` set to true, `rule_pack`, `rule_pack_version`, a plain
notice that findings do not establish authorship, and `findings`. Each finding
MUST contain `rule`, `title`, `message`, `start`, `end`, `line`, `column`, and
`evidence`. `text[start:end]` MUST equal `evidence`, with Unicode code-point
offsets and one-based line and column. Findings MUST be sorted by start, then
rule.

#### Scenario: A known phrase produces an addressable finding

- **WHEN** an English document contains a phrase from an enabled rule
- **THEN** the finding's `evidence` is exactly `text[start:end]` and its line and column point to that text

#### Scenario: An improve block describes the returned text

- **WHEN** `/v1/improve` returns a final text and the option is true
- **THEN** every advisory offset indexes that returned text, not the source

### Requirement: The first rule pack is fixed and quiet on controls

Version 1.0.0 of the `editorial-register` pack MUST contain exactly these 16
rules: `assistant-residue`, `knowledge-limit-disclaimer`,
`stock-ai-phrasing`, `staged-opener`, `dramatic-closer`,
`borrowed-authority`, `inflated-significance`, `sales-language`,
`arguing-with-no-one`, `fake-candid-opener`, `not-x-not-y-fragment`,
`drama-question`, `worth-noting-filler`, `kicker-suspense`,
`imagine-a-world`, and `truth-is-simple-assertion`.

#### Scenario: Every listed rule is present and fires on its example

- **WHEN** the pack runs on the documented positive example for any listed rule
- **THEN** a finding with that `rule` identifier is returned

#### Scenario: The frozen control set stays quiet

- **WHEN** the pack runs on every document in the 32-document frozen test control set
- **THEN** no finding is returned

### Requirement: Matching follows the parsed prose and its exclusions

The advisory MUST match parsed prose only. It MUST ignore direct quotations,
inline code, fenced code, tables and front matter. It MUST not add a finding
for typography, emphasis, hyphenation or passive voice.

#### Scenario: Quoted and code text is not an advisory finding

- **WHEN** a quotation or a code block contains text that matches an advisory rule
- **THEN** no advisory finding is returned for that text

#### Scenario: Excluded typography never fires

- **WHEN** a document contains only curly quotes, em dashes, bold text or passive voice
- **THEN** no editorial advisory finding is returned for those traits

### Requirement: Unsupported languages are not checked

For a request whose language is not English, the block MUST have
`status: not_applicable`, `reason_code: language_unsupported`, and an empty
`findings` list. For English, `status` MUST be `checked`.

#### Scenario: A non-English document is not called checked

- **WHEN** an English advisory request is made for a German document
- **THEN** the block has `status: not_applicable` and no findings

### Requirement: The check is deterministic and local

The same request MUST produce the same findings. The advisory MUST NOT call a
model, use the network, or add a new data store. It MUST work on `/v1/score`
when no model is configured.

#### Scenario: Repeated requests match and make no model call

- **WHEN** the same text is requested twice with the option on
- **THEN** both advisory blocks are equal and no inference client is called

### Requirement: The opt-in value is part of improve cache identity

When idempotency caching is enabled, a cached response MUST follow the
request's `editorial_advisory` value. The flag MUST be part of the cache
fingerprint.

#### Scenario: Cached results do not cross the opt-in boundary

- **WHEN** the same text is requested with the same idempotency key once without the option and once with it
- **THEN** the second response contains its own advisory block and the first keeps none
