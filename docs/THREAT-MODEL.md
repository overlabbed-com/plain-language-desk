# Threat Model — plain-language-desk

**Updated:** 2026-12-19 16:30 UTC (8:30 AM Pacific) after the residual remediation.

## Scope

The service accepts prose, scores it with a deterministic ruleset, and can
rewrite it through an operator-configured OpenAI-compatible endpoint. It has
HTTP, browser, MCP, and command-line surfaces. It stores no database and no
accounts. Prose travels to the model endpoint chosen by the operator.

## Trust boundaries

| # | Boundary | Direction | Controls now in place |
|---|---|---|---|
| TB1 | Caller → HTTP/MCP/browser | inbound | Fail-closed auth, constant-time token check, multiple tokens, shared ingress-nginx rate and connection limits in the Kubernetes kit, per-pod rate/concurrency backstop, request size and schema limits, bounded deadline, masked error envelopes. |
| TB2 | Service → model endpoint | outbound | Operator-set HTTPS URL, scheme check, reserved body keys rejected, minimal retries with backoff and Retry-After, no secrets in prompts or logs, response parsing and reasoning strip. |
| TB3 | Deploy platform → service | platform | Non-root, read-only root, dropped capabilities, seccomp profile, no service-account token, Namespace, PDB, readiness probe, explicit ingress and HTTPS-only egress policy in the Kubernetes kit. |
| TB4 | CI → registry | supply chain | Hashed lockfiles, pinned actions, same Python minor in test and image, proof and scan before push, keyless cosign signatures on each arch digest and the index, CycloneDX SBOM attestation, GitHub build provenance, digest verification script, and Kyverno admission policy. |
| TB5 | Service → local scorer | local | Manifest hashes and Ed25519 signature, minimal environment, process-group kill and reap, CPU/memory/file limits, output cap, timeout, concurrency cap. |

## Threats and status

| ID | Threat | Status and evidence |
|---|---|---|
| T1 | Rewrite drops facts, obligations, links, quotations, or structure | **Controlled by a deterministic gate and an explicit human gate.** `preservation.py` checks literals, URLs, paths, code, tables, quotation identity, front matter, headings, list counts, named entities, modality, negation, and protected terms. Failing candidates are rejected. The desk disables Accept, Copy, and Download until the reviewer ticks the meaning-preservation confirmation. Residual: the machine cannot prove semantic equivalence; the human owns that decision. |
| T2 | Rewrite attack leaks reasoning or prompt instructions | **Partially controlled.** Leading reasoning blocks (case-insensitive, unclosed, analysis) and provider reasoning fields are ignored. Document and audience are delimited as data. System prompts carry an ignore-instructions guard. Residual: model compliance is probabilistic. |
| T3 | Prompt injection through document or audience | **Reduced.** Audience is capped at 500 characters and delimited. Document text is delimited. The model has no tools. Residual: harmful or inaccurate prose can still be generated; the preservation gate and review UI are the second line. |
| T4 | Scorer subprocess reads service secrets | **Fixed.** `scorer.py` passes a minimal environment. A probe scorer cannot see `PROBE_SECRET`. Process groups are killed on timeout and cancellation. |
| T5 | Tampered or third-party bundle runs code | **Reduced.** Shipped bundles verify against an Ed25519 manifest and trusted key. Modified files fail loading even in development mode. Untrusted bundles are allowed only with `ALLOW_UNSIGNED_BUNDLES=1`. Residual: a compromised release signing key or a deliberately trusted bundle can still execute code. |
| T6 | Compute or cost exhaustion | **Reduced with a shared ingress gate.** The Kubernetes Ingress enforces 300 requests per minute and 20 connections before traffic reaches any service replica. AgentCore uses its platform service quotas. Per-pod rate limits, scoring/model concurrency caps, 90-second default improve deadline, subprocess timeout and limits, and output cap remain in-process backstops. |
| T7 | Unauthenticated public endpoint | **Closed by default.** Non-probe traffic requires `AUTH_TOKEN`/`AUTH_TOKENS` or explicit `ALLOW_ANONYMOUS=1` or a loopback bind. `/readyz` reports auth configuration. AgentCore defaults to `AGENTCORE_AUTH_MODE=iam`: AgentCore Runtime's AWS_IAM inbound authorizer requires SigV4, the stock AWS CLI works, and the container sets `ALLOW_ANONYMOUS=1` only behind that gate. `app` mode requires an application token and a header-capable proxy or authorizer. |
| T8 | Broken ruleset or scorer causes wrong status | **Fixed.** Missing or invalid bundles return 503 `ruleset_unavailable`; `/readyz` returns 503; `/score` and `/improve` share the same mapping. |
| T9 | Temporary path or internals leak | **Fixed.** Responses omit the temp path. Errors use fixed messages and codes. MCP errors contain only the stable code and safe message. |
| T10 | Invalid model configuration overrides prompts | **Fixed.** `INFERENCE_EXTRA_JSON` rejects reserved keys such as `model`, `messages`, and `tools`. Configuration validates at startup. |
| T11 | Slow or failing upstream holds a worker | **Reduced.** Overall deadline, per-attempt timeout, retry cap with backoff and Retry-After, cancellation, and partial best-draft return. Residual: the first model response can still take until the configured timeout. |
| T12 | CI publishes a different image than it tested | **Fixed in workflow design.** Each architecture builds, proves, scans, signs, attests its CycloneDX SBOM, records build provenance, and pushes its own digest; publish creates an index over those digests without rebuilding, signs the index, records its provenance, and runs `scripts/verify-image.sh` for the index and the signed amd64 SBOM. The optional Kyverno policy enforces the same keyless signature identity at admission. |
| T13 | Logs expose prose or secrets | **Controlled.** Structured request logs carry route, status, duration, ruleset, and request ID only. No prose, prompts, or tokens are logged. |
| T14 | Malicious UI content executes script | **Controlled in UI design.** The desk uses `textContent` and DOM nodes only. A strict content security policy allows only same-origin requests and inline assets. |
| T15 | Cache retains prose | **Optional and bounded.** Cache is off by default. When enabled it is in-memory, bounded, keyed by idempotency key and fingerprint, and expires after TTL. It never writes to disk. |

## Residual remediation status

| Prior residual | Status | Evidence |
|---|---|---|
| Image signing and provenance attestation | **Closed in workflow and verification.** | `ci.yml` pins the cosign installer and `actions/attest-build-provenance`; signs each arch digest and the index; attaches CycloneDX SBOM attestations; verifies the index and SBOM; `scripts/verify-image.sh` and the Kyverno policy are tested locally. |
| AgentCore application bearer header | **Closed by platform authorizer.** | `AGENTCORE_AUTH_MODE=iam` is the default, uses AgentCore's AWS_IAM SigV4 gate, sets `ALLOW_ANONYMOUS=1` inside the runtime, and refuses conflicting app tokens. `app` mode is for a header-capable proxy. Mock deploy tests show both modes. |
| Per-replica rate and concurrency limits | **Closed at shared ingress; per-pod limits remain backstops.** | `deploy/k8s/ingress.yaml` is in the Kustomization and sets ingress-nginx `limit-rpm: 300` and `limit-connections: 20`. The controller must be the cluster's shared ingress data plane. AgentCore uses platform quotas. |
| Human review for heuristic preservation | **Closed as an explicit UI gate.** | The draft panel requires the reviewer to confirm they compared the original and draft before Accept, Copy, or Download becomes enabled. The machine never claims semantic proof. |

## Remaining risks and boundaries

1. The preservation gate remains deterministic and heuristic. A named-entity
   or modality false positive can reject a valid rewrite. Semantic equivalence
   is a human judgment the UI now requires before release actions.
2. A compromised release signing key could sign a malicious ruleset. Keep the
   private key in release custody, rotate the public key on compromise, and
   review bundle diffs.
3. Model quality, bias, and cost depend on the operator's chosen endpoint.
4. A production Kubernetes deploy needs operator-supplied values: the model
   endpoint, a real Secret, and the published release digest pinned in the
   release overlay. No live cluster, AgentCore, or GitHub Actions run is
   available in this offline session; those live apply steps remain
   operator/release actions.

## Accepted design choices

- No accounts, billing, or server-side document library.
- Deterministic scope statements instead of certification claims.
- Explicit `ALLOW_ANONYMOUS=1` for open development use.
- Temporary scoring files only, with no stored prose by default.
