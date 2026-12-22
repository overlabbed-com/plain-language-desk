# Plain-Language Desk evaluation corpus — datasheet

## Purpose

This corpus is the public, rights-cleared evaluation set for the Plain-Language
Desk (R-30/R-31). It supplies authoritative snapshots, human-adjudicated labels
(in this seed release, agent-assisted and disclosed below), derived defect
fixtures, benign lookalikes, and canaries so the deterministic scoring and form
preservation code can be measured against fixed targets in offline replay.
A public document is authoritative only for its own snapshot and labels; it is
not universal style truth or current fact.

## Corpus owner

- **Owner role:** `corpus_owner` (the maintainer role recorded in
  `evals/thresholds.json`).
- **Intake route:** open an issue at
  <https://github.com/overlabbed-com/plain-language-desk/issues> with the title
  prefix `[corpus rights]` or `[corpus correction]`, or use GitHub private
  vulnerability reporting for sensitive reports.
- **Target response time:** acknowledgement within 5 business days.
- **Corrective path:** follow `TAKEDOWN-RUNBOOK.md`; changes land only through a
  pull request to `main` and never rewrite old result reports.

## Version and size

- **Corpus version:** `2026.12.22`
- **Manifest items:** 184 total — 120 source snapshots (20 per genre across six
  genres) plus 60 derived fixtures, 2 canaries, and 2 metadata-only `link_only`
  records.
- **Genres:** `incident_update`, `security_briefing`, `technical_runbook`,
  `architecture_reference`, `readme_api_doc`, `plain_language_guidance`.
- **Splits:** per genre, source snapshots are assigned 25% or more to `test`
  (test split 58 assessed items including inherited fixtures); derived fixtures
  always inherit their parent's split and near-duplicate cluster. `dev` and
  `calibration` supply annotation and future tuning data. Test items and their
  labels are frozen in `test_freeze.json`.

## Sources

Snapshots are whole public files pinned by commit or revision: Wikitech incident
documentation (CC BY-SA 4.0); OWASP ASVS 5.0.0 and OWASP Top 10:2025
(CC BY-SA 4.0); Kubernetes documentation, OpenTelemetry documentation, and
GitHub Docs (CC BY 4.0); The Rust Programming Language book (MIT OR Apache-2.0);
Go documentation (BSD-3-Clause); Microsoft Writing Style Guide (CC BY 4.0);
18F Content Guide (CC0 1.0); and READMEs from FastAPI, HTTPX, Pydantic, and
other permissively licensed repositories. Exact URLs, versions, retrieval UTC
dates, licences, scopes, and attribution strings are in `manifest.json` and
`ATTRIBUTIONS.md`. Two noncommercial/no-derivatives sources (Google SRE Workbook
chapter; ASSET dataset README) are metadata-only `link_only` records; they have
no stored text, labels, quotes, mutations, or gated metrics.

## Labels and rubrics

Each snapshot and derived item has `labels/<id>.json` with the rubric version
and SHA-256 (`rubrics/plain-language-eval-v1.json`), rater count and identities,
adjudication record (third adjudicator, original ratings preserved), expected
findings per ruleset, anchored rubric criteria, and material claims. Every claim
verdict (`supported`, `contradicted`, `not_established`) carries the exact source
quote, source version, and source content SHA-256. Derived fixtures never edit
their parent; they have their own identifier, label hash, inherited split, and a
`mutation_parent` and `mutation_type`.

**Known limitation (disclosed, not hidden):** this seed release was built inside
an automated engineering session. The two rater passes and third-adjudicator
records are deterministic agent-assisted annotations from exact quotes and
deterministic scoring evidence, not independent trained human raters. Every
label records `annotation_origin: "agent_assisted_deterministic_v1"`,
`human_raters: false`, and per-rater `origin`, `human: false`, and `trained:
false` fields so no reader mistakes them for human authority. The inter-rater
alpha reported by the runner is measured on those original ratings. Before
treating the corpus as human authority, the corpus owner must recruit
independent trained raters for the test split and a stratified dev sample,
re-run adjudication, and re-issue `test_freeze.json`. The runner and thresholds
are ready for that step.

## Rights

Only `snapshot` items with redistribution and derivative rights are present.
Each snapshot records a single `licensed_scope`. Kubernetes documentation
snapshots are prose-only excerpts with fenced code samples removed; no
Apache-2.0 code sample remains in a CC BY 4.0 snapshot. Rust Book chapters are
covered by their single dual licence expression `MIT OR Apache-2.0`. Licence
texts/URLs are pinned to the source commit or canonical licence URL. Share-alike
duties for CC BY-SA 4.0 items are retained in each derived fixture's
attribution. `excluded` items are rejected by validation. Public access alone
is not treated as a redistribution right.

## Known gaps

- Labels are agent-assisted (see above); no live model or human rewrite
  acceptance has been run yet.
- Replay covers deterministic scoring and form preservation only. The advisory
  semantic guard (R-33), the local grammar/terminology pass (R-34), and
  live-model rewrite ranking (R-35) are disabled/excluded until their own paths
  land; their metric groups are present and report not enabled.
- Per-genre test slices hold 9–11 assessed items, below the 20-item minimum, so
  per-genre gate decisions correctly report `inconclusive: no promotion`. Only
  the overall slice (58 assessed test items) drives gates.
- `link_only` items are excluded from all gated metrics and never read as passed.
- Live mode is not implemented by this offline replay runner; it fails closed
  with a nonzero exit code rather than contacting a model endpoint.

## Tool and style-rule licence inventory

- Evaluation runtime: Python 3.12 standard library only (`pytest` for tests);
  replay makes no network or model calls and uses no external style-rule engine.
- Shipped rulesets: `faa-plain-language` (FAA Order 1000.36A / *Writing
  User-Friendly Documents*, U.S. federal work), `iso-24495` (ISO 24495-1:2023
  working proxies), `asd-ste100` (ASD-STE100 Issue 9 structural categories),
  and `din-8581` (DIN 8581-1:2024 working proxies). The GENI/ISO/DIN standards
  texts themselves are not redistributed here; only the project's mechanical
  proxy rule data is used.
- Repository code: MIT License (Copyright (c) 2026 overlabbed-com).
- Pinned reference baseline modules under `evals/reference/baseline/` were
  copied from the same MIT-licensed repository at commit
  `fe25b7505afc759d46789ba0c22360f6a47d891a`.

## Runtime and live-output handling

Replay bounds are declared in `evals/thresholds.json`: overall timeout 120 s,
per-item timeout 5 s, bounded concurrency 4 (replay executes sequentially), retry
cap 0, CI requests/limits of 1–2 CPU and 512Mi–1Gi memory. Live mode declares a
25 USD cost cap and 600 s timeout. If live mode is later enabled, raw outputs
must go under `evals/runs/<run_id>/`; access is limited to repository maintainers
and named evaluation reviewers; raw outputs are deleted 90 days after the
promotion decision unless a reviewed report cites them. Credentials never enter
reports, raw output archives, or logs.
