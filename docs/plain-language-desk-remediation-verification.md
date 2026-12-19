# Plain-Language Desk — Remediation Verification Record

**Recorded:** 2026-12-19 16:19 UTC (08:19 AM Pacific)
**Residual follow-up:** 2026-12-19 16:30 UTC (08:30 AM Pacific)
**Baseline before the change:** commit `6065f95`
**Implementation branch:** `illegal-penguin`

This record captures the results of the verification run after the remediation
specification was implemented.

## Passing checks

| Check | Command or instrument | Observed result |
|---|---|---|
| Unit and integration suite with coverage | `/tmp/pld-venv/bin/python -m pytest tests -q --cov=plain_language_desk --cov-report=term --cov-fail-under=75` | 127 passed; total coverage 80.32%; threshold 75 reached |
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

## Residual remediation after commit 504a572

| Residual named in 504a572 | Change | Verification |
|---|---|---|
| Container image signing, provenance attestation, and admission verification | CI pins the cosign installer and GitHub provenance action. It signs each architecture digest and the published index with keyless cosign, attaches CycloneDX SBOM attestations, records build provenance, and verifies the index and signed amd64 SBOM. `scripts/verify-image.sh` checks signature, provenance, and SBOM for a digest. `deploy/k8s/kyverno-verify-image.yaml` is the optional Kyverno admission policy. | PyYAML parses the workflow. Manifest tests assert permissions, pinned actions, signing, attestation, verification, and SBOM commands. Mocked cosign and gh runs pass for a valid digest and fail for a bad signature or tag. Policy YAML checks the image pattern, workflow identity, and issuer. Live GitHub OIDC signing was not run here. |
| AgentCore application bearer header | `AGENTCORE_AUTH_MODE=iam` is the default. AgentCore's AWS_IAM inbound authorizer requires a SigV4-signed identity, the stock AWS CLI supplies it, and the container sets `ALLOW_ANONYMOUS=1` behind that gate. Deploy refuses conflicting app tokens. `AGENTCORE_AUTH_MODE=app` remains for a header-capable proxy and requires `AUTH_TOKEN`/`AUTH_TOKENS`. | Mocked AWS CLI deploy runs cover IAM mode, conflicting IAM + token refusal, app mode token requirement, private input JSON contents, and absence of secrets in process arguments. Bash syntax and existing local smoke with bearer auth pass. No live AgentCore deployment was made. |
| Per-replica rate and concurrency limits | `deploy/k8s/ingress.yaml` is part of the Kustomization. It sets ingress-nginx `limit-rpm: 300`, `limit-burst-multiplier: 2`, and `limit-connections: 20` before traffic reaches any service replica. The cluster ingress controller is the shared data plane; per-pod app limits remain backstops. AgentCore uses platform quotas. | `kubectl kustomize deploy/k8s` renders one Ingress. `test_ingress_enforces_shared_rate_and_connection_limits` checks annotations and backend. |
| Heuristic preservation and human review | The draft panel adds a required review confirmation. Accept, Copy, and Download stay disabled until the reviewer ticks that they compared the original and draft and confirm the meaning is unchanged. The server still never claims semantic proof. | API/UI test checks the confirmation control, the `reviewConfirmed()` gate, and all three action guards. Inline script passes `node --check`. |

## Flagged items that cannot be resolved in this offline session

- **Live verification:** no live Kubernetes apply, AgentCore deployment, or
  GitHub Actions run happened. Those steps need real credentials and a
  release push. Local tests, mocks, renders, and syntax checks cover the repo
  changes only.
- **Production Kubernetes inputs:** the real model endpoint, real Secret
  values, and a published release image digest are operator and release
  inputs. The base kit remains a template until the production overlay
  supplies them and pins the published digest. Inventing those values would
  make the overlay false.
- **Operational and external risks:** release signing key custody and model
  quality, bias, and cost depend on operators and the chosen endpoint. They
  remain documented boundaries in the threat model, not code defects.
