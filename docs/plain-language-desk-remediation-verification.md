# Plain-Language Desk — Remediation Verification Record

**Recorded:** 2026-12-19 16:19 UTC (08:19 AM Pacific)
**Baseline before the change:** commit `6065f95`
**Implementation branch:** `illegal-penguin`

This record captures the results of the verification run after the remediation
specification was implemented.

## Passing checks

| Check | Command or instrument | Observed result |
|---|---|---|
| Unit and integration suite with coverage | `/tmp/pld-venv/bin/python -m pytest tests -q --cov=plain_language_desk --cov-report=term --cov-fail-under=75` | 121 passed; total coverage 80.32%; threshold 75 reached |
| Spec coverage | `python3 scripts/check_spec_coverage.py --log /tmp/pld-coverage-final.log` | PASS; 46 findings defined, indexed, and mapped; 0 unaddressed; 28 requirements supported; 0 unsupported |
| Local smoke suite with auth and a fake model | `deploy/agentcore/smoke.py --local ... --auth-token ...` | 8 of 8 checks passed; report `/tmp/pld-smoke-report.json` says `all_pass: true` |
| Spec writing score | vendored WPS/1.4 scorer | 90 (bar 80) |
| README writing score | vendored WPS/1.4 scorer | 100 (bar 80) |
| Security policy writing score | vendored WPS/1.4 scorer | 90 (bar 80) |
| Threat model writing score | vendored WPS/1.4 scorer | 99 (bar 80) |
| AgentCore deployment guide writing score | vendored WPS/1.4 scorer | 87 (bar 80) |
| Kubernetes render | `kubectl kustomize deploy/k8s` | Rendered; includes Namespace, Deployment, Service, ServiceAccount, ConfigMap, PodDisruptionBudget, NetworkPolicy |
| Workflow syntax | PyYAML parse of `.github/workflows/ci.yml` | Valid |
| Shell syntax | `bash -n` on deploy, teardown, invoke, and image proof scripts | Valid |
| Python syntax | `python3 -m compileall -q src tests deploy/agentcore/smoke.py` | Valid |
| Wheel contents | `uv build --wheel` then `unzip -l` | Includes scoring engine, static UI, ruleset manifests, and trusted keys |
| AgentCore deploy mock | Mocked AWS CLI run with `AUTH_TOKEN` only | Exit 0; token present in private input JSON; token absent from process arguments |
| Teardown mock | Exact-name runtime list with decoy names | Deleted only the two exact target runtimes and their log groups |

## What the implementation changed

- **Scoring engine:** One shared parser, sentence splitter, banding rule, and
  report shape for all four bundles. Every finding carries exact source
  offsets, line, column, title, severity, citation, and suggestion. The
  vendored WPS/1.4 file remains hash-pinned and parity-tested.
- **Exemptions and language:** Documents below the bundle threshold or with no
  prose return 200 `exempt` with nullable fields. Unsupported languages and
  bundle language mismatches return 422. The Chinese green-100 defect is gone.
- **Rewrite integrity:** A deterministic preservation gate checks literals,
  links, paths, code, tables, front matter, headings, list counts, named
  entities, modality, negation, and protected terms. Minimal mode rejects
  unrelated edits. Rejected candidates never become final text.
- **Model client:** Validated configuration, reserved-key rejection, pooled
  connections, safe retries with backoff and Retry-After, deadline handling,
  reasoning stripping, usage tracking, bounded idempotency cache, and chunked
  rewriting for large documents.
- **API and MCP:** Versioned `/v1` routes, legacy aliases, strict request
  models, one error envelope, shared validation, ruleset discovery and action
  catalog, readiness, Prometheus metrics, fail-closed auth with rotation,
  per-caller rate limits, concurrency limits, request IDs, and structured logs.
- **Browser desk:** Same-origin interface with paste or file open, ruleset and
  mode selection, score and findings highlights, source exclusions,
  side-by-side diff, preservation report, round history, explicit Accept, Copy,
  Download, cancel, token handling in session storage, and safe DOM rendering.
- **CLI and batch:** `plain-language-desk score` for files and directories with
  JSON output and fail-under exit gates; batch HTTP scoring endpoint.
- **Rulesets:** Signed manifests with Ed25519 and trusted keys; schema
  validation; conformance scope in every response; configurable exemption
  threshold; per-bundle language; house acronyms moved to an explicit
  extension list; documentation matches code.
- **Deployments and CI:** Namespace, PDB, Secret example, digest-friendly image
  reference, readiness probe on `/readyz`, non-root proof check, hashed
  lockfiles, matching Python minors, exact-digest multi-arch publishing without
  rebuild, and safer AgentCore deploy/teardown scripts.
- **Documentation and tests:** README, security policy, threat model, bundle
  ruleset docs, deployment guide, regression tests, preservation tests,
  security tests, CLI tests, manifest tests, and smoke coverage.

## Unchecked or residual items

- No live Kubernetes apply, no live AgentCore deployment, and no live GitHub
  Actions run happened in this session.
- Container image signing and provenance attestation are not wired into the
  CI workflow. The workflow locks dependencies, proves and scans each
  architecture, and publishes exact proved digests with SBOM artifacts.
- The stock AWS CLI for AgentCore Runtime has no option to add the
  application `Authorization` header. Local smoke with bearer auth passes.
  AgentCore auth needs a platform authorizer or a header-capable invoke route.
- Rate and concurrency limits are in-memory per process. A multi-replica
  deployment needs a shared ingress limit for global quotas.
- The preservation gate is heuristic. It catches literal, modal, and structure
  loss but cannot prove semantic equivalence; the UI asks for human review.
- The Kubernetes base example requires an overlay to supply the model endpoint
  and a real Secret. The production image digest must be pinned in the release
  overlay.
