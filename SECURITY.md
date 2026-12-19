# Security policy

## Reporting a vulnerability

Do not open a public issue for a security problem. Use GitHub's private
vulnerability reporting on this repository (Security tab → Report a
vulnerability). If that is unavailable, contact the maintainers through the
org and we will set up a private channel.

Include what you found, how you triggered it, the image digest you ran, and
your assessment of impact. A minimal reproduction is worth more than a long
essay.

## Scope

In scope: the service under `src/`, the HTTP and MCP surfaces, the scoring
and rewrite pipeline, the container build, the CI workflow, the deployment
kits, and the ruleset integrity mechanism. Out of scope: the inference backend
you choose; denial of service that your ingress or platform rate limit already
bounds; and volumetric scanning of a public instance.

## Current posture

The service keeps no database and no accounts. It writes a temporary file only
for the scoring subprocess and removes it after each call. Optional improve
caching is off by default, bounded in memory, keyed by idempotency key, and
cleared on restart. Submitter prose is sent to the operator-configured model
endpoint and is never logged or persisted.

Auth is fail-closed. Without `AUTH_TOKEN` or `AUTH_TOKENS`, non-probe routes
refuse traffic unless `ALLOW_ANONYMOUS=1` is set or the bind host is loopback.
Token checks use constant-time comparison. 401 responses include
`WWW-Authenticate: Bearer`. Multiple tokens support rotation.

Scoring subprocesses run with a minimal environment that excludes service
secrets, in their own session, under CPU, memory, file, and timeout limits.
The service kills the process group on timeout or cancellation; it caps
subprocess output, bounds concurrency, rate limits HTTP and MCP callers, and
enforces an overall improve deadline.

Shipped ruleset bundles carry SHA-256 manifests signed with Ed25519 and are
verified at load. An unsigned development bundle requires
`ALLOW_UNSIGNED_BUNDLES=1`, and the response records that the bundle is not
verified.

The Kubernetes kit enforces shared ingress-nginx request and connection
limits before traffic reaches any replica. The in-process limits remain
backstops. The draft panel requires a reviewer to confirm the meaning before
Accept, Copy, or Download becomes enabled. The machine gate cannot prove
semantic equivalence, so that judgment stays with the reviewer. Remaining
operational and external risks are listed in
[docs/THREAT-MODEL.md](docs/THREAT-MODEL.md).
