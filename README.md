# Plain-Language Desk

The desk scores prose against a chosen plain-language ruleset. It returns
explainable findings and can produce a draft rewrite through an
OpenAI-compatible model. The rewrite must pass a deterministic preservation
check before the desk calls it verified.

The service has a versioned HTTP API under `/v1`, an MCP surface at `/mcp`,
and an optional browser desk at `/` and `/desk`. The browser desk is off by
default and turns on with `ENABLE_UI=1`. The container runs on Kubernetes and
Amazon Bedrock AgentCore Runtime.

## What a score means

A score measures the mechanical rules of the active ruleset only. It is not
certification. Every response includes the ruleset scope and its limits.
The FAA bundle excludes its advisory judgment rules. The ISO bundle uses
working proxies, not ISO clauses. The ASD-STE100 bundle does not check the
licensed dictionary. The German DIN bundle checks mechanical proxies only.

The rewrite loop is monotonic. It never returns a lower score than the best
draft it has seen. It also gates the draft on facts, numbers, link targets,
paths, code blocks, tables, front matter, headings, list items, named
entities, modality, negation, and protected terms. A candidate that fails a
hard check is rejected. Soft differences such as a renamed heading mark the
draft as needing review. A draft with `needs_review` or `unverified`
preservation never reports `passed: true`.

The preservation check is deterministic and heuristic. It catches dropped
literals, changed modality, and lost structure. It does not prove semantic
equivalence. A person should review the draft diff before publishing it.

## Quick start with Docker

```sh
docker run --rm -p 8080:8080 \
  -e AUTH_TOKEN=replace-with-a-long-token \
  -e INFERENCE_BASE_URL=https://your-gateway.example/v1 \
  -e INFERENCE_MODEL=your-model \
  -e INFERENCE_API_KEY=$TOKEN \
  ghcr.io/overlabbed-com/plain-language-desk:latest
```

To use the browser desk, add `-e ENABLE_UI=1` and open
`http://localhost:8080/`. Paste the token into its access-token field.
Without `ENABLE_UI=1`, `/` and `/desk` return 404 and the API and MCP work
unchanged. The server refuses anonymous requests unless you set
`ALLOW_ANONYMOUS=1` or bind to a loopback address.

Score prose with the HTTP API:

```sh
curl -s localhost:8080/v1/score \
  -H "Authorization: Bearer $AUTH_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"text":"It shall be noted that the aforementioned provisions are required to be verified before work starts. The operator checks every step and records the result in the shared folder. The team reviews the record daily and confirms each item before the next shift begins. The lead signs the record and files it for the audit."}'
```

Ask for a draft rewrite:

```sh
curl -s localhost:8080/v1/improve \
  -H "Authorization: Bearer $AUTH_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"text":"…","mode":"full","audience":"ship engineers"}'
```

`mode=minimal` keeps every sentence that has no finding unchanged. `mode=full`
can restyle prose, but both modes pass the same preservation gate. The legacy
paths `/score` and `/improve` remain aliases of the versioned routes.

## API surfaces

| Route | Purpose |
|---|---|
| `POST /v1/score` | Deterministic score with findings, exact source spans, rule metadata, conformance scope, and result hash. |
| `POST /v1/improve` | Preservation-gated draft rewrite with round trace, preservation report, provenance, and optional idempotency cache. |
| `POST /v1/score/batch` | Score up to a configured number of documents and return per-document reports plus median and below-bar count. |
| `GET /v1/rulesets` | List installed rulesets, languages, modes, defaults, integrity status, and conformance scope. |
| `GET /v1/rulesets/{id}` | Return one ruleset and its rule catalog. |
| `GET /healthz`, `GET /ping` | Liveness probes. They stay cheap and open. |
| `GET /readyz` | Readiness: ruleset, scorer, scratch space, auth configuration, and model configuration. |
| `GET /metrics` | Prometheus metrics. Requires auth when tokens are configured. |
| `POST /mcp` | Native MCP tools `score_prose`, `improve_prose`, and `list_rulesets`. |

Errors use one shape for HTTP and MCP:

```json
{"error": {"code": "validation_error", "message": "text: String should have at least 1 character", "request_id": "req_…"}}
```

Status codes distinguish invalid input, auth failure, missing ruleset, rate
limits, upstream failure, unconfigured model, and the overall deadline.
Unexpected errors return `internal_error` with no internal details.

## Configuration

| Variable | Meaning | Default |
|---|---|---|
| `AUTH_TOKEN` | Bearer token for API and MCP access. | unset |
| `AUTH_TOKENS` | Extra comma-separated tokens for rotation. | empty |
| `ALLOW_ANONYMOUS` | Set `1` to allow an open service explicitly. | unset |
| `ENABLE_UI` | Set `1` to serve the browser desk at `/` and `/desk`. Off means API and MCP only. | unset |
| `INFERENCE_BASE_URL` | OpenAI-compatible base URL, ending at `/v1`. | unset |
| `INFERENCE_MODEL` | Model name for rewrites. | unset |
| `INFERENCE_API_KEY` | Bearer key for the model endpoint, if needed. | empty |
| `INFERENCE_TIMEOUT` | Per-attempt timeout in seconds. | `120` |
| `INFERENCE_MAX_RETRIES` | Retries for network, 408, 429, and 5xx errors, from 0 through 5. | `2` |
| `INFERENCE_MAX_TOKENS` | Optional output token cap. | unset |
| `INFERENCE_EXTRA_JSON` | Additional JSON body fields. Reserved fields such as `model` and `messages` are rejected. | empty |
| `ALLOW_INSECURE_INFERENCE` | Set `1` to permit plain HTTP to a non-loopback endpoint. | unset |
| `MAX_ROUNDS` | Default improve rounds, from 1 through 5. | `3` |
| `IMPROVE_DEADLINE` | Overall improve deadline in seconds. | `90` |
| `IMPROVE_CACHE_ENABLED` | Set `1` to enable the bounded in-memory idempotency cache. | unset |
| `IMPROVE_CACHE_TTL` | Cache time to live in seconds. | `300` |
| `RULESET_PATH` | Bare bundle name or path to another bundle. | shipped FAA bundle |
| `BAR` | Effective bar override, from 1 through 100. | bundle value, 80 |
| `SCORER_TIMEOUT` | Subprocess timeout in seconds. | `60` |
| `RATE_LIMIT_PER_MINUTE` | Per-caller token bucket, shared across HTTP and MCP. Zero disables it. | `300` |
| `MAX_CONCURRENT_SCORES` | Max scoring subprocesses. | `8` |
| `MAX_CONCURRENT_MODEL_CALLS` | Max concurrent model requests. | `8` |
| `CONCURRENCY_QUEUE_TIMEOUT` | Seconds a request waits for a slot before 429. | `5` |
| `MAX_SINGLE_PASS_CHARS` | Documents above this size use block-aligned chunk rewriting. | `12000` |
| `BATCH_MAX_DOCUMENTS` | Max documents in one batch request. | `50` |
| `ALLOW_UNSIGNED_BUNDLES` | Set `1` for development bundles without a signed manifest. | unset |
| `BUNDLE_TRUSTED_KEYS` | Optional path to a trusted public-key file. | shipped keys |

## Ruleset bundles

Each bundle is a directory with `ruleset.json`, `RULESET.md`, two rewrite
prompts, a `scorer.py` entrypoint, goldens, and a signed `manifest.json`.
Load rejects a bundle with bad config, a missing prompt, a scorer version
mismatch, or a hash/signature mismatch. Development bundles need
`ALLOW_UNSIGNED_BUNDLES=1`; production bundles verify against
`trusted_keys.json`.

Four bundles ship in the package: `faa-plain-language` (default),
`iso-24495`, `asd-ste100`, and `din-8581`. A request can choose any installed
bundle with `ruleset`. Language detection rejects unsupported text and
reports a mismatch between the document and the selected bundle unless the
caller sets `language_override`.

A bundle with fewer prose words than its `exempt_below_words` value returns
`exempt`. It does not receive a numeric score. Exempt input makes zero model
calls unless `force=true`.

## Command-line scoring

```sh
plain-language-desk score docs/ --ruleset faa-plain-language --bar 80 --json
plain-language-desk score README.md --fail-under 80
```

The command uses the same scoring engine as the API. It returns non-zero when
a scored document falls below the threshold. Exempt documents are reported
separately and do not fail the gate.

## Development

```sh
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -e '.[dev]'
.venv/bin/python -m pytest tests -q
.venv/bin/python -m plain_language_desk
```

The test suite covers the HTTP and MCP contracts, preservation gates,
ruleset integrity, subprocess isolation, model retries, deadlines, rate
limits, CLI behavior, deployment manifests, and agent scripts. The project
locks runtime and development dependencies with hashes.

## Deploying

The Kubernetes kit includes a Namespace, Deployment, Service, ConfigMap,
ServiceAccount, Ingress, PodDisruptionBudget, NetworkPolicy, and an example
Secret. Readiness uses `/readyz`. The Ingress enforces a shared ingress-nginx
rate limit of 300 requests per minute and 20 connections before traffic
reaches any service replica. The Deployment requires an auth token Secret and
a model endpoint in your overlay. Pin the image by digest for production.

CI signs each architecture digest and the published index with keyless
cosign, attaches a CycloneDX SBOM attestation, and records GitHub build
provenance. `scripts/verify-image.sh` checks the signature, provenance, and
SBOM for a digest. `deploy/k8s/kyverno-verify-image.yaml` is an optional
Kyverno admission policy for clusters that enforce signatures.

The AgentCore kit uses the AgentCore IAM authorizer by default. The stock AWS
CLI signs `InvokeAgentRuntime` with SigV4, so no application bearer header is
needed. The kit also builds the runtime request JSON in a private temporary
file so secrets stay out of process arguments. See
[deploy/agentcore/README.md](deploy/agentcore/README.md).

## Provenance

The vendored WPS/1.4 scorer stays byte-identical and hash-pinned as the
parity reference. All four shipped bundles score through the shared engine,
which keeps exact source offsets and applies the same parser, exemption,
banding, and report shape. The FAA rules and goldens match WPS/1.4 on the
original fixtures. `tests/test_parity.py` fails if the vendored reference
changes or loses its exemptions.
