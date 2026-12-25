# api-contract Specification

## Purpose

Define the shared access contract for the service: the HTTP and MCP surfaces, their authentication and error presentation, and the request, health, and observability guarantees around them.

## Requirements

### Requirement: The service exposes a versioned HTTP API and opt-in desk

The service SHALL expose `POST /v1/score`, `/v1/improve`, and `/v1/score/batch`; `GET /v1/rulesets`, `/v1/rulesets/{id}`, `/v1/profiles`, and `/v1/profiles/{id}`; the legacy `POST /score` and `/improve` aliases; and `/healthz`, `/ping`, `/readyz`, and `/metrics`. `/` and `/desk` SHALL return 404 unless `ENABLE_UI` is truthy (`1`, `true`, `yes`, or `on`, case-insensitive).

#### Scenario: Legacy aliases match the versioned route
- **WHEN** a caller posts to `/score` or `/improve`
- **THEN** the response uses the same scoring or rewrite contract as the `/v1` route

#### Scenario: The desk is opt-in
- **WHEN** `ENABLE_UI` is not enabled
- **THEN** `/` and `/desk` return 404 while the API routes keep working

#### Scenario: An unknown path is not-found
- **WHEN** a caller requests an unknown path
- **THEN** the service returns HTTP 404 in the shared error envelope

### Requirement: The MCP surface exposes three tools with shared validation

The service SHALL expose an MCP surface with exactly `score_prose`, `improve_prose`, and `list_rulesets` tools. They SHALL use the same input validation, defaults, and result fields as the HTTP API where their arguments exist; `score_prose` omits the rewrite-only `protected_terms` and `glossary` arguments. MCP failures MUST be tool errors of the form `<code>: <message>` without an HTTP error envelope or internal exception text.

#### Scenario: The MCP tool list is bounded
- **WHEN** a client lists the MCP tools
- **THEN** it sees `score_prose`, `improve_prose`, and `list_rulesets`

#### Scenario: Invalid MCP input fails like HTTP input
- **WHEN** an MCP caller omits required text or exceeds a request bound
- **THEN** the tool fails with the same validation rule and no internal detail

#### Scenario: MCP has no batch or profile tool at this baseline
- **WHEN** a client searches the MCP tool list for batch, ruleset detail, or profile tools
- **THEN** none are present

### Requirement: Authentication fails closed and supports rotation

The service SHALL fail closed unless a token is configured or anonymous access is allowed by `ALLOW_ANONYMOUS=1` or a loopback `HOST` (`127.0.0.1`, `localhost`, `::1`). With tokens configured, only a constant-time-matched `Authorization: Bearer` token passes; a miss MUST return 401 plus `WWW-Authenticate: Bearer`, and anonymous settings MUST NOT bypass it. With no tokens and no allowed anonymous mode, return 503 `auth_unconfigured`. `AUTH_TOKENS` SHALL add rotating tokens.

#### Scenario: Unconfigured authentication denies access
- **WHEN** no token is set, the host is not loopback, and anonymous access is not allowed
- **THEN** a protected request returns HTTP 503 with code `auth_unconfigured`

#### Scenario: A missing or wrong bearer token is rejected
- **WHEN** tokens are configured and the request has no valid bearer token
- **THEN** the service returns HTTP 401 with a `WWW-Authenticate: Bearer` header

#### Scenario: A rotated token is accepted
- **WHEN** a token from `AUTH_TOKENS` is presented
- **THEN** authentication succeeds

#### Scenario: Anonymous settings never bypass configured tokens
- **WHEN** tokens are configured and `ALLOW_ANONYMOUS=1` is set
- **THEN** a request without a bearer token still returns HTTP 401

#### Scenario: Health checks remain open
- **WHEN** a caller requests `/healthz`, `/ping`, or `/readyz` without a token
- **THEN** the request is allowed

### Requirement: Errors use one HTTP envelope and a request identity

The HTTP service SHALL return errors as `{"error": {"code", "message", "request_id", "details"}}` (`details` optional) with `X-Request-ID`. It SHALL accept a caller request ID matching `[A-Za-z0-9._-]{1,64}` or generate one. Route responses SHALL also set `X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer`; early auth/rate rejections MAY omit them. Validation failures MUST be 422 and unhandled failures MUST be 500 `internal_error`; 429 responses SHALL include `Retry-After`.

#### Scenario: Validation errors use the envelope
- **WHEN** a request has invalid input
- **THEN** the response is HTTP 422 with `error.code`, `error.message`, and `error.request_id`

#### Scenario: The caller request ID is echoed
- **WHEN** a caller supplies a valid `X-Request-ID`
- **THEN** the response carries that value in the response header and error body

#### Scenario: An internal failure is masked
- **WHEN** an unhandled error occurs
- **THEN** the response is HTTP 500 with code `internal_error` and no exception details

### Requirement: Rate and concurrency limits protect the service

The service SHALL apply a per-caller rate limit (default 300 requests per 60-second sliding window; zero disables it) and separate scoring and model-call concurrency limits (default 8 each) in each worker process. These limits are per process and not shared across replicas. Exhausted rate or queue limits MUST return HTTP 429 with `Retry-After`; a queue wait beyond the default 5 seconds SHALL return 429 `server_busy`.

#### Scenario: A caller that exceeds the rate is throttled
- **WHEN** a caller exceeds the configured requests per minute
- **THEN** the service returns HTTP 429 with `Retry-After` and a `retry_after` detail

#### Scenario: A full queue returns busy
- **WHEN** the concurrency queue wait exceeds its timeout
- **THEN** the service returns HTTP 429 with code `server_busy`

#### Scenario: Rate limiting can be disabled
- **WHEN** `RATE_LIMIT_PER_MINUTE` is 0
- **THEN** the per-caller rate limit does not reject requests

### Requirement: Liveness, readiness, and metrics report different truths

`/healthz` and `/ping` SHALL return HTTP 200 `{"ok": true}` without authentication. `/readyz` SHALL return 200 only when the ruleset, scorer, scratch, auth, and model-configuration checks pass; `ALLOW_SCORE_ONLY=1` may mark the missing model check as skipped-and-ok. Otherwise it returns 503 with per-check detail. `/metrics` SHALL expose Prometheus text and MUST require authentication when tokens exist.

#### Scenario: Liveness survives a broken dependency
- **WHEN** a required dependency is unavailable
- **THEN** `/healthz` still returns 200 while `/readyz` returns 503

#### Scenario: Readiness names the failed check
- **WHEN** readiness fails
- **THEN** the body's `checks` object identifies which check is not ok

#### Scenario: Metrics are authenticated when tokens exist
- **WHEN** tokens are configured and a caller requests `/metrics` without one
- **THEN** the request is rejected with 401

### Requirement: Logs and metrics avoid document content

The service SHALL emit structured request events with request IDs, route, status, duration, and ruleset, and SHALL expose counters for requests, latency, auth failures, rate and concurrency rejections, and optional-check outcomes. Logs and metrics MUST NOT contain document text, prompts, or credentials.

#### Scenario: A request log carries no prose
- **WHEN** a request is scored or rewritten
- **THEN** its event log contains route, status, duration, ruleset, and request ID but not the document text

#### Scenario: Auth failures are countable
- **WHEN** an unauthenticated protected request occurs
- **THEN** the auth-failure metric is incremented
