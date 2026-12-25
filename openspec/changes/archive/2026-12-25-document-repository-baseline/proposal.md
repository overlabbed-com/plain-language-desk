# Proposal

## Why

The repository ships a working plain-language service, but its OpenSpec spec store is empty. Without a baseline, a future change to scoring, rewriting, access, evaluation, or delivery has to invent the "current" requirements from scratch and reviewers have no fixed reference for what changed.

This change records the behavior that exists at commit `e563f5cc3696cd30395fc63bbe38557d3586897f` as the initial capability baseline. It is a documentation change: it neither adds nor changes runtime behavior.

## What Changes

- Add the first OpenSpec change, `document-repository-baseline`, with a proposal, capability delta specs, design, and validation tasks.
- Document the current externally observable contract in eight ADDED capabilities: scoring, rewrite verification, ruleset bundles, domain profiles, the HTTP/MCP contract, evaluation, the browser desk, and release delivery.
- State the evidence and limits of the baseline: the current code, tests, documentation, and CI are the source of truth, while unimplemented ideas such as live evaluation are recorded as unavailable rather than as requirements the system already meets.
- Leave the change active for review. Archive it only after approval.

## Capabilities

### New Capabilities

- `scoring`: deterministic score requests, findings, pass/band/exemption semantics, language handling, batch scoring, and the CLI score gate.
- `rewrite-verification`: the improve loop, deterministic preservation gate, verification disclosure, optional checks, limits, and provenance.
- `rulesets`: installed ruleset bundles, conformance scope, validation, integrity, and parity with the pinned reference scorer.
- `domain-profiles`: opt-in versioned profiles, audience presets, and rewrite-only protected terms and glossary.
- `api-contract`: HTTP and MCP surfaces, fail-closed authentication, error handling, request limits, health, readiness, and metrics.
- `evaluation`: the rights-bound public corpus, offline replay, pre-registered thresholds, and the explicit refusal of live mode.
- `browser-desk`: the opt-in, review-only browser interface and its safety and accessibility contract.
- `release-delivery`: the hardened container, Kubernetes and AgentCore kits, and the proved-artifact CI pipeline.

### Modified Capabilities

None. The repository has no existing OpenSpec capability specs.

## Impact

- Adds only OpenSpec planning artifacts under `openspec/changes/document-repository-baseline/`.
- No application code, API, deployment manifest, dependency, data, or runtime behavior changes.
- Once archived, these requirements become the starting `openspec/specs/` baseline for later OpenSpec changes.
