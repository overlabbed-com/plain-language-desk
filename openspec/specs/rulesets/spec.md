# rulesets Specification

## Purpose

Define the installed determinacy rulesets: their declared scope and limits, how a caller selects one, how bundle integrity is verified, and how every emitted rule is documented.

## Requirements

### Requirement: Installed rulesets declare their scope and limits

The service SHALL ship four ruleset bundles: `faa-plain-language` (default), `iso-24495`, `asd-ste100`, and `din-8581`. Each bundle MUST declare its language, version, bar, supported modes, and `conformance_scope` with standard, edition, mechanical rule count, excluded items, and limits. A mechanical score MUST NOT be presented as certification.

#### Scenario: The ruleset inventory lists four bundles
- **WHEN** a caller requests `GET /v1/rulesets`
- **THEN** the response lists the four installed bundles and names the default

#### Scenario: Scope limits are explicit
- **WHEN** a caller reads a bundle's conformance metadata
- **THEN** it names the standard, edition, mechanical rules, excluded judgments, and its limits

#### Scenario: The verdict is not certification
- **WHEN** a score response reports a high score
- **THEN** the response still states that the result is a mechanical score, not certification

### Requirement: Ruleset selection is per request and failures are typed

The service SHALL accept a per-request `ruleset` selector and use the default bundle when it is absent. `GET /v1/rulesets` SHALL list installed bundles and the default, and `GET /v1/rulesets/{id}` SHALL return that bundle's metadata and rule catalog. An unknown requested bundle MUST return 404 `ruleset_not_found`; an unloadable active bundle MUST return 503 `ruleset_unavailable`.

#### Scenario: A request uses the bundle it names
- **WHEN** a caller sends a score request with `ruleset: "iso-24495"`
- **THEN** the response identifies the ISO bundle and uses its bar and rules

#### Scenario: Unknown bundle is not-found
- **WHEN** the request names a bundle that is not installed
- **THEN** the service returns HTTP 404 with code `ruleset_not_found`

#### Scenario: A broken active bundle is unavailable
- **WHEN** the configured active bundle fails to load
- **THEN** the service returns HTTP 503 with code `ruleset_unavailable`

### Requirement: Bundle loads validate structure, version, hashes, and signature

The service SHALL validate a bundle's schema, version, required prompts, scorer version, conformance scope, and file hashes before use. Shipped bundles MUST carry a manifest verified with Ed25519 against trusted keys; an unsigned or tampered bundle MUST fail to load. `ALLOW_UNSIGNED_BUNDLES=1` SHALL relax this only for non-shipped development bundles.

#### Scenario: A tampered file fails the load
- **WHEN** a file listed in a bundle manifest has changed from its recorded hash
- **THEN** the bundle fails to load and is not used

#### Scenario: Unsigned development bundles need the explicit flag
- **WHEN** a non-shipped bundle has no valid signature and the development flag is unset
- **THEN** the service rejects the bundle

#### Scenario: A signed shipped bundle loads
- **WHEN** a shipped bundle's manifest verifies against the trusted keys
- **THEN** the service reports its integrity and may use it for scoring

### Requirement: Shipped bundles share one scoring engine and the pinned parity reference

The service SHALL score all shipped bundles through one shared parser, sentence splitter, banding rule, and report shape that preserve exact source offsets. The vendored WPS/1.4 scorer MUST stay byte-identical and hash-pinned as the parity reference; the FAA bundle's rules and goldens MUST match it on the original fixtures.

#### Scenario: The shared shape holds across bundles
- **WHEN** the same prose is scored with each installed bundle, using `language_override: true` where its language differs
- **THEN** each response exposes the same report shape and exact source offsets

#### Scenario: Parity catches drift
- **WHEN** the vendored parity reference changes or loses an exemption
- **THEN** the parity test fails

### Requirement: The rule catalog covers emitted rules

`GET /v1/rulesets/{id}` SHALL expose a rule catalog with each rule's identifier, title, requirement, deduction, citation, suggestion, and category. Every rule identifier a scorer can emit MUST exist in that catalog; all shipped catalog entries have category `mechanical`.

#### Scenario: Every finding has a catalog entry
- **WHEN** a finding uses a rule identifier
- **THEN** the bundle's rule catalog contains an entry for that identifier

#### Scenario: Catalog entries explain the rule
- **WHEN** a caller reads one rule catalog entry
- **THEN** it includes the rule's requirement, deduction, citation, suggestion, and category
