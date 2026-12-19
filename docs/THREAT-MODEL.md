# Threat Model — plain-language-desk

**Updated:** 2026-12-19 15:52 UTC (7:52 a.m. Pacific) after the remediation implementation.

## Scope

The service accepts prose, scores it with a deterministic ruleset, and can
rewrite it through an operator-configured OpenAI-compatible endpoint. It has
HTTP, browser, MCP, and command-line surfaces. It stores no database and no
accounts. Prose travels to the model endpoint chosen by the operator.

## Trust boundaries

| # | Boundary | Direction | Controls now in place |
|---|---|---|---|
| TB1 | Caller → HTTP/MCP/browser | inbound | Fail-closed auth, constant-time token check, multiple tokens, rate limit, concurrency cap, request size and schema limits, bounded deadline, masked error envelopes. |
| TB2 | Service → model endpoint | outbound | Operator-set HTTPS URL, scheme check, reserved body keys rejected, minimal retries with backoff and Retry-After, no secrets in prompts or logs, response parsing and reasoning strip. |
| TB3 | Deploy platform → service | platform | Non-root, read-only root, dropped capabilities, seccomp profile, no service-account token, Namespace, PDB, readiness probe, explicit ingress and HTTPS-only egress policy in the Kubernetes kit. |
| TB4 | CI → registry | supply chain | Hashed lockfiles, pinned actions, same Python minor in test and image, proof and scan before push, publish index built from proved digests. |
| TB5 | Service → local scorer | local | Manifest hashes and Ed25519 signature, minimal environment, process-group kill and reap, CPU/memory/file limits, output cap, timeout, concurrency cap. |

## Threats and status

| ID | Threat | Status and evidence |
|---|---|---|
| T1 | Rewrite drops facts, obligations, links, or structure | **Controlled by a gate, not solved semantically.** `preservation.py` checks literals, URLs, paths, code, tables, front matter, headings, list counts, named entities, modality, negation, and protected terms. Failing candidates are rejected. Soft changes require review. Residual: heuristic limits and human review remain necessary. |
| T2 | Rewrite attack leaks reasoning or prompt instructions | **Partially controlled.** Leading reasoning blocks (case-insensitive, unclosed, analysis) and provider reasoning fields are ignored. Document and audience are delimited as data. System prompts carry an ignore-instructions guard. Residual: model compliance is probabilistic. |
| T3 | Prompt injection through document or audience | **Reduced.** Audience is capped at 500 characters and delimited. Document text is delimited. The model has no tools. Residual: harmful or inaccurate prose can still be generated; the preservation gate and review UI are the second line. |
| T4 | Scorer subprocess reads service secrets | **Fixed.** `scorer.py` passes a minimal environment. A probe scorer cannot see `PROBE_SECRET`. Process groups are killed on timeout and cancellation. |
| T5 | Tampered or third-party bundle runs code | **Reduced.** Shipped bundles verify against an Ed25519 manifest and trusted key. Modified files fail loading even in development mode. Untrusted bundles are allowed only with `ALLOW_UNSIGNED_BUNDLES=1`. Residual: a compromised release signing key or a deliberately trusted bundle can still execute code. |
| T6 | Compute or cost exhaustion | **Reduced.** Per-caller rate limit, scoring/model concurrency caps, 90-second default improve deadline, subprocess timeout and limits, output cap. Residual: limits are per replica and in memory; a distributed deployment needs a shared gateway limit. |
| T7 | Unauthenticated public endpoint | **Closed by default.** Non-probe traffic requires `AUTH_TOKEN`/`AUTH_TOKENS` or explicit `ALLOW_ANONYMOUS=1` or a loopback bind. `/readyz` reports auth configuration. AgentCore deploy refuses a public runtime without auth. |
| T8 | Broken ruleset or scorer causes wrong status | **Fixed.** Missing or invalid bundles return 503 `ruleset_unavailable`; `/readyz` returns 503; `/score` and `/improve` share the same mapping. |
| T9 | Temporary path or internals leak | **Fixed.** Responses omit the temp path. Errors use fixed messages and codes. MCP errors contain only the stable code and safe message. |
| T10 | Invalid model configuration overrides prompts | **Fixed.** `INFERENCE_EXTRA_JSON` rejects reserved keys such as `model`, `messages`, and `tools`. Configuration validates at startup. |
| T11 | Slow or failing upstream holds a worker | **Reduced.** Overall deadline, per-attempt timeout, retry cap with backoff and Retry-After, cancellation, and partial best-draft return. Residual: the first model response can still take until the configured timeout. |
| T12 | CI publishes a different image than it tested | **Fixed in workflow design.** Each architecture builds, proves, scans, and pushes its own tag; publish creates an index over those digests without rebuilding. Residual: image signing and admission verification are not yet wired into the workflow. |
| T13 | Logs expose prose or secrets | **Controlled.** Structured request logs carry route, status, duration, ruleset, and request ID only. No prose, prompts, or tokens are logged. |
| T14 | Malicious UI content executes script | **Controlled in UI design.** The desk uses `textContent` and DOM nodes only. A strict content security policy allows only same-origin requests and inline assets. |
| T15 | Cache retains prose | **Optional and bounded.** Cache is off by default. When enabled it is in-memory, bounded, keyed by idempotency key and fingerprint, and expires after TTL. It never writes to disk. |

## Residual risks

1. Rate and concurrency limits are per process. Replicas and AgentCore
   sessions need a shared ingress limit for global budgets.
2. The preservation gate is deterministic and heuristic. It does not prove
   semantic equivalence, and a named-entity or modality false positive can
   reject a valid rewrite.
3. Image signing, provenance attestation, and admission verification remain
   follow-up work in the CI workflow. Rule bundles are signed; container
   images currently rely on immutable digest publishing and GHCR access.
4. AgentCore's `aws` CLI does not expose a custom request header option for
   application bearer tokens. The deploy kit forwards `AUTH_TOKEN` and
   supports it in local smoke runs, but an AgentCore caller needs a
   verified header-capable invocation route or platform authorizer.
5. A compromised release signing key could sign a malicious ruleset. Keep the
   private key in release custody, rotate the public key on compromise, and
   review bundle diffs.
6. Model quality, bias, and cost depend on the operator's chosen endpoint.

## Accepted design choices

- No accounts, billing, or server-side document library.
- Deterministic scope statements instead of certification claims.
- Explicit `ALLOW_ANONYMOUS=1` for open development use.
- Temporary scoring files only, with no stored prose by default.
