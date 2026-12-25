# prose-preservation Specification

## Purpose

Defines the quotation-identity guarantee for rewrite candidates: preserved
direct quotations keep their exact words through the preservation gate.

## Requirements

### Requirement: Changed direct quotations reject a candidate

The preservation result MUST include a `quotations` check. For every clearly
matched double-quoted span, the candidate MUST keep the source inner text
after whitespace normalization. A changed quotation MUST reject the candidate
and record a `quotations` drop.

#### Scenario: Quoted wording changes

- **GIVEN** the source contains the direct quotation “The fire started in the kitchen.”
- **WHEN** a candidate changes it to “The blaze began in the kitchen.”
- **THEN** the result status is `rejected`
- **AND** `dropped` contains an entry whose category is `quotations`

#### Scenario: Whitespace does not create a quotation change

- **GIVEN** the source contains a direct quotation whose words are unchanged
- **WHEN** a candidate changes only the whitespace inside that quotation
- **THEN** the quotation check records no drop and no change

#### Scenario: Quoted numbers keep their own check

- **GIVEN** the source contains a direct quotation with the number “3 pm”
- **WHEN** a candidate changes that number to “4 pm”
- **THEN** the result is `rejected` with `numbers_units` evidence

### Requirement: A missing quote or changed delimiters needs review

When a source quotation is missing, or its inner text is unchanged but its
enclosing quotation marks change, the result MUST be `needs_review` and MUST
record a `quotations` change. Another hard check that also fires may reject
the candidate.

#### Scenario: A source quotation is removed

- **GIVEN** the source contains a direct quotation
- **WHEN** a candidate removes that quotation and no hard check fails
- **THEN** the result status is `needs_review`
- **AND** `changed` contains an entry whose category is `quotations`

#### Scenario: Only the quotation marks change

- **GIVEN** the source contains the quotation “The valve is closed.”
- **WHEN** a candidate changes only the quotation marks around the same words
- **THEN** the result status is `needs_review` and no `quotations` drop is recorded

### Requirement: Ambiguous quote marks do not create quotation findings

Quote marks that do not form a clearly matched direct quotation MUST NOT
create a `quotations` finding. This includes apostrophes, unmatched quotation
marks, and quotation marks inside inline code or fenced code blocks. The
check covers straight and curly double-quoted spans only.

#### Scenario: An apostrophe is not a quotation

- **GIVEN** a source contains an apostrophe in a word such as `don't`
- **WHEN** the preservation check compares an unchanged candidate
- **THEN** no `quotations` finding is recorded

#### Scenario: An unmatched quotation mark is not a quotation

- **GIVEN** a source has one unmatched double-quote character
- **WHEN** the preservation check runs
- **THEN** the unmatched mark does not create a `quotations` finding

#### Scenario: Quoted text in code keeps its own check

- **GIVEN** a source contains quotation marks inside an inline code span
- **WHEN** the preservation check runs
- **THEN** no `quotations` finding is recorded for that span

### Requirement: Prompt provenance covers the full instruction

The reported prompt hash MUST cover the complete instruction sent to the
model, including the global data-boundary guard. It MUST change when that
instruction changes.

#### Scenario: The prompt hash follows the effective instruction

- **WHEN** the global instruction text changes
- **THEN** the reported prompt hash is calculated from the new full
  instruction text
