# Design

## Context

This change establishes the repository's first OpenSpec baseline. Commit `e563f5cc3696cd30395fc63bbe38557d3586897f` is `main` after the OpenSpec initialization commit; the application behavior below it is unchanged from `e256c0249d507acc0df0794cbdb468c5687fe05a`. `openspec/specs/` is empty, so there are no existing capability requirements to modify.

The baseline was derived from the code, tests, and current documents rather than from the older gap analysis alone. The main evidence is `README.md`, `docs/plain-language-desk-gap-analysis-and-spec.md`, `docs/plain-language-desk-remediation-verification.md`, `docs/ACCESSIBILITY.md`, `docs/OBSERVABILITY.md`, and `docs/THREAT-MODEL.md`; the implementation in `src/plain_language_desk/`; and the tests in `tests/`. A green CI run for the baseline commit (run `51805232306`) passed the `test`, `image-arm64`, `image`, and `publish` jobs.

The repository has two different ideas called "baseline". This change is the as-built repository baseline: the behavior that ships now. It is not the evaluation reference snapshot under `evals/reference/baseline/`, nor the evaluation `reference_commit` in `evals/thresholds.json`.

Known limits are part of the evidence, not hidden. Live evaluation is not implemented and `--mode live` exits with `live_mode_unavailable`; the corpus seed labels are agent-assisted (`human_raters: false`); and the pinned Playwright end-to-end keyboard and accessibility audit is not yet wired into the repository. README's phrase "one error shape for HTTP and MCP" is imprecise: the HTTP envelope is JSON, while MCP returns tool errors as text; the `api-contract` spec records the observed behavior.

## Goals / Non-Goals

**Goals:**
- Give the repository a reviewed, versioned baseline for the behavior that already ships.
- Make the baseline broad enough to cover the main user and operator contracts: scoring, rewrite verification, rulesets, profiles, the API contract, evaluation, the browser desk, and release delivery.
- State requirements as observable outcomes with scenarios that a reviewer or test can check.
- Keep each requirement traceable to current code, tests, or documentation so a later change can tell whether a requirement has actually changed.

**Non-Goals:**
- No product code, API, deployment, dependency, data, or runtime behavior changes.
- No fix for the known gaps listed above; this change records the current state, including those limits.
- No exhaustive line-by-line documentation of internal classes, frameworks, or implementation.
- No archive in this planning step; archive happens only after review.

## Decisions

### 1. Record the baseline as a change, not by editing `openspec/specs/` directly

The default `spec-driven` schema is the right container: a proposal explains the need, the specs hold the ADDED requirements, design captures the approach, and tasks verify the promotion path. It also gives the baseline a review gate. Writing directly into `openspec/specs/` or setting `skip_specs: true` would bypass that gate and leave the repository without the contract this change is meant to create. `ADDED Requirements` is correct because no existing requirement blocks need a MODIFIED delta.

### 2. Use eight cohesive capabilities

The split is by durable system behavior, not by endpoint or file:

- `scoring` — deterministic score requests, findings, pass/band/exemption, language, batch and CLI.
- `rewrite-verification` — the improve loop, preservation gate, verification disclosure, optional checks, and provenance.
- `rulesets` — bundle inventory, scope, validation, integrity, shared engine, and catalog.
- `domain-profiles` — opt-in profile and audience configuration and rewrite-only terminology inputs.
- `api-contract` — HTTP and MCP access, authentication, errors, limits, health, readiness, and metrics.
- `evaluation` — corpus rights, replay, thresholds, and the live-mode refusal.
- `browser-desk` — the opt-in review interface and its safety and accessibility contract.
- `release-delivery` — packaging, deployments, and the proof-based CI pipeline.

A single catch-all capability would make change impact opaque. Smaller capabilities let a later change modify one contract without pulling in unrelated requirements.

### 3. State externally observable behavior and evidence-backed limits only

Requirements use `SHALL`/`MUST` for outcomes a caller, operator, or reviewer can observe and give one behavior per requirement. Scenarios use concrete conditions and outcomes. Internal function names, libraries, and step-by-step code choices stay out of the specs; file paths appear only where they are part of the contract (for example `evals/thresholds.json`).

The baseline deliberately does not convert plans into promises. Live evaluation, a browser end-to-end suite, and other items absent from the shipped implementation are recorded as limits or risks, not as requirements the system already meets. Where prose and implementation disagree, the implementation and tests win, and the discrepancy is called out in this design.

### 4. Validate the artifact set, then promote it

The change is checked with `openspec validate document-repository-baseline --strict` and its artifact status must report all four artifacts done before review. After approval, archive promotes the ADDED requirements into `openspec/specs/`. Future behavior changes should use MODIFIED, REMOVED, or RENAMED deltas against that baseline.

The local `pytest` suite could not run in the available Python environments because the dev dependencies are absent. The baseline therefore claims the green CI run for `e563f5c`, not a separately measured local pass count.

## Risks / Trade-offs

- **Baseline drift:** the specs are a snapshot of `e563f5c`; a later change could alter code without updating them. → Require OpenSpec changes for future behavior changes and treat an archived spec as the starting point for those deltas.
- **Documentation lag:** README and the historical gap analysis are not always the current contract. → Prefer source and tests; record the MCP-vs-HTTP error-shape discrepancy here instead of repeating the ambiguous README wording.
- **Over-broad requirements:** a large baseline costs review attention and can turn implementation details into obligations. → Keep capabilities cohesive, requirements single-behavior, and scenarios observable; leave internal structure out.
- **False confidence from a record:** the baseline documents an implementation that still has known limits. → Keep those limits visible in this design and in the requirements that refuse live mode or require human confirmation; do not describe the baseline as certification.
- **Unrun local verification:** the local test suite failed due to missing dev packages. → The evidence for this change is the successful CI run on the same commit plus direct inspection; do not claim a local pass count.
- **A later archive could drift from review:** promotion happens after review and strict validation. → Re-run strict validation and compare the archive diff before committing it.

## Migration Plan

1. Review this change and its eight capability specs; resolve any disagreement with the stated limits.
2. Run `openspec validate document-repository-baseline --strict` and confirm the status reports the proposal, specs, design, and tasks done.
3. After approval, archive the change. Confirm the capability files appear under `openspec/specs/` and the change is in `openspec/changes/archive/`.
4. For later behavior changes, start a new OpenSpec change and use MODIFIED/REMOVED/RENAMED deltas against this baseline.

**Rollback:** before archive, delete `openspec/changes/document-repository-baseline/`. After archive, revert the archive commit and remove the newly promoted spec files; the change directory returns to the active list.
