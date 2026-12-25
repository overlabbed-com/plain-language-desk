# domain-profiles Specification

## Purpose

Define the opt-in domain profile layer: versioned vocabulary and audience settings that adjust a base ruleset without hiding the unmodified result.

## Requirements

### Requirement: Profile selection is explicit and typed

The service SHALL expose `GET /v1/profiles` and `GET /v1/profiles/{id}` and accept optional `profile` and `audience_preset` selectors on score and improve requests. Unknown profiles MUST return 404 `profile_not_found`, a wrong version 422 `profile_version_mismatch`, and a base-ruleset conflict 422 `profile_ruleset_mismatch`. Omitting a profile MUST leave pre-profile scoring fields unchanged.

#### Scenario: Profiles are listed
- **WHEN** a caller requests `GET /v1/profiles`
- **THEN** the response lists the installed profiles with their identifiers and versions

#### Scenario: Unknown profile is not-found
- **WHEN** a request names a profile that is not installed
- **THEN** the service returns HTTP 404 with code `profile_not_found`

#### Scenario: A conflicting ruleset is rejected
- **WHEN** a request pairs a profile with a ruleset other than the profile's base ruleset
- **THEN** the service returns HTTP 422 with code `profile_ruleset_mismatch`

### Requirement: A selected profile exposes its base result and overrides

A request without a profile MUST leave the pre-profile fields byte-identical to the base ruleset result. With a profile, top-level `score`, `bar`, `band`, `passed`, and `findings` SHALL report the selected policy result, and the response SHALL include the unchanged `base_result`, a `profile` block with its identifier and version, and every override with its reason.

#### Scenario: The base result survives the profile
- **WHEN** a profile changes the score or findings
- **THEN** `base_result` still contains the unmodified base-ruleset scoring fields

#### Scenario: No profile means no adjustment
- **WHEN** a request omits `profile`
- **THEN** its top-level scoring fields equal `base_result` and no profile block is applied

#### Scenario: Overrides are visible
- **WHEN** a selected profile changes a threshold or allows a term
- **THEN** the `profile` block lists the override and its reason

### Requirement: Profiles allow only declared, narrow overrides

A profile SHALL be versioned data declaring `id`, `version`, `base_ruleset`, audience presets, approved terms, an acronym allowlist, a genre checklist, prompt guidance, and scoring overrides. Scoring overrides MUST be limited to domain identifier handling and passive-ratio thresholds; any scoring change not declared by the selected profile MUST NOT occur.

#### Scenario: Unapproved terms still get the normal finding
- **WHEN** a term is absent from the selected profile's allowlist
- **THEN** the normal ruleset finding still applies

#### Scenario: An approved term suppresses only its named finding
- **WHEN** a term is in the profile's approved terms
- **THEN** the covered acronym finding is suppressed without changing unrelated rules

#### Scenario: Unknown override keys fail validation
- **WHEN** a profile declares a scoring override outside the allowed fields
- **THEN** the profile fails validation and is not served

### Requirement: Audience presets and terminology inputs are bounded and scoped

The service SHALL provide versioned audience presets and allow bounded free-text audience. Request-level `protected_terms` SHALL allow at most 200 non-empty terms and 20,000 characters; `glossary` SHALL allow at most 100 entries with 200-character terms and definitions. These inputs MUST NOT change the plain-language `score`, `bar`, or `band`; they SHALL be protected during rewriting and allowed as terms in the optional grammar pass. Malformed values MUST return 422.

#### Scenario: A protected term changes rewriting only
- **WHEN** a caller adds a valid `protected_terms` entry
- **THEN** the scoring result is unchanged and the term is protected during rewrite

#### Scenario: An over-bound term list is rejected
- **WHEN** `protected_terms` contains 201 entries or exceeds 20,000 characters
- **THEN** the service returns HTTP 422 with a validation error

#### Scenario: A preset is reported
- **WHEN** a caller selects an audience preset
- **THEN** the response names the selected preset and its version, or `custom` for free text

### Requirement: Profile data is validated and integrity-bound

The service SHALL validate each profile's required fields, enums, bounds, version, base ruleset, and manifest hash before use. Shipped profiles MUST match the manifest hash; when `PROFILES_DIR` points elsewhere, unsigned profiles MAY load only with `ALLOW_UNSIGNED_BUNDLES=1`. Malformed or mismatched data MUST raise a typed profile error and MUST NOT be silently accepted.

#### Scenario: A manifest hash mismatch rejects the profile
- **WHEN** a profile file does not match the manifest hash
- **THEN** the profile does not load and the service reports a typed profile error

#### Scenario: A missing required field rejects the profile
- **WHEN** a profile omits a required field
- **THEN** the profile fails validation

#### Scenario: All shipped profiles have the required presets
- **WHEN** the shipped profiles load
- **THEN** each declares the five required audience presets and a base ruleset
