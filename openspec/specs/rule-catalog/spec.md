# rule-catalog Specification

## Purpose

Defines the public catalog for each scoring rule, so a caller can see what the
rule requires, why a finding applies, and what a fixed version looks like.

## Requirements

### Requirement: Every rule carries violation and fix examples

The ruleset detail response MUST include an `examples` object on every rule.
The object MUST contain non-empty `violation` and `fix` strings that illustrate
the rule's requirement and its stated deduction. An `examples` object MAY also
include a non-empty `keep` string for a common legitimate use. Existing title,
requirement, deduction, citation, and category fields MUST remain.

#### Scenario: Every shipped rule has both examples

- **WHEN** a caller requests the rule catalog for any shipped ruleset
- **THEN** every rule entry has a non-empty `examples.violation` string
- **AND** every rule entry has a non-empty `examples.fix` string

#### Scenario: A keep example illustrates a false-positive guard

- **WHEN** a rule entry has an `examples.keep` value
- **THEN** that value is a non-empty string and is presented as valid writing,
  not as an additional violation

### Requirement: A rule without examples fails catalog validation

Loading a shipped ruleset MUST fail when any rule it can emit has a missing or
empty required example. The error MUST name the rule identifier.

#### Scenario: The catalog refuses a rule with no examples

- **GIVEN** a shipped ruleset has a rule whose `examples.fix` is empty
- **WHEN** the ruleset catalog is validated
- **THEN** validation fails and reports the rule identifier

### Requirement: Examples do not alter scoring

Rule examples MUST NOT change the score, deduction, finding text, or any
routing decision. They document the rule and do not add a rule.

#### Scenario: Adding examples leaves scoring unchanged

- **WHEN** a rule receives new example text
- **THEN** the score and findings for a fixed input are unchanged
