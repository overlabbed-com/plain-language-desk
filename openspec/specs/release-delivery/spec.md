# release-delivery Specification

## Purpose

Define how the service is packaged, deployed, and proved: a minimal non-root container, hardened cluster kits, and CI that publishes only the exact artifacts it has proved and signed.

## Requirements

### Requirement: The container image is minimal and runs non-root

The container image SHALL use digest-pinned Python base images, run as uid 65532 in a distroless image with no shell, include only runtime dependencies installed from hash-locked requirements, and expose the service on port 8080. It MUST NOT require root or a writable root filesystem.

#### Scenario: The image has no shell
- **WHEN** the image is built
- **THEN** the proof checks that a shell is unavailable and the runtime is non-root

#### Scenario: The base images are digest-pinned
- **WHEN** the Dockerfile is inspected
- **THEN** both the builder and runtime base images are pinned by digest

#### Scenario: The application round-trips in the image
- **WHEN** the image proof runs
- **THEN** a score request succeeds and the configured port override is respected

### Requirement: The Kubernetes kit enforces hardening and availability

The Kustomize kit SHALL include a Namespace, ServiceAccount, ConfigMap, Service, Deployment, PodDisruptionBudget with minimum 1, NetworkPolicy, and Ingress. The Deployment SHALL run non-root with a read-only root filesystem, no service-account token, seccomp RuntimeDefault, `/readyz` readiness, `/healthz` liveness and startup, and Ingress limits of 300 requests per minute and 20 connections.

#### Scenario: The kit renders all objects
- **WHEN** the Kustomization is rendered
- **THEN** the Namespace, Deployment, Service, ServiceAccount, ConfigMap, PodDisruptionBudget, NetworkPolicy, and Ingress are present

#### Scenario: The pod hardening is declared
- **WHEN** the Deployment is inspected
- **THEN** it declares a non-root user, read-only root filesystem, no privilege escalation, no service-account token, and a RuntimeDefault seccomp profile

#### Scenario: Probes and disruption budget are configured
- **WHEN** the Deployment and PodDisruptionBudget are inspected
- **THEN** readiness uses `/readyz`, liveness uses `/healthz`, and `minAvailable` is at least 1

### Requirement: AgentCore auth uses IAM by default and keeps secrets out of argv

The AgentCore kit SHALL use `AGENTCORE_AUTH_MODE=iam` by default and SHALL require an application bearer token when `app` mode is selected. It MUST pass secrets through a private temporary JSON file, never in process arguments, and SHALL implement only `NETWORK_MODE=PUBLIC` at this baseline.

#### Scenario: IAM mode configures no bearer token
- **WHEN** the AgentCore deployment uses the default auth mode
- **THEN** it enables AWS IAM authorizer access and refuses a conflicting token configuration

#### Scenario: App mode requires a token
- **WHEN** `AGENTCORE_AUTH_MODE=app` is chosen without a token
- **THEN** deployment refuses to proceed

#### Scenario: The token is not in argv
- **WHEN** the deploy command runs
- **THEN** the token appears only in a private temporary input file, not in the process arguments

### Requirement: CI proves and signs both architectures before publishing

The CI workflow SHALL use SHA-pinned actions and prove both `amd64` and `arm64` images: build, hardened round-trip proof, Trivy CRITICAL/HIGH scan, CycloneDX SBOM, and digest push only after success. On `main` it SHALL sign per-architecture digests, publish a multi-arch index from those exact digests, sign the index, attach provenance and SBOM attestations, and verify the result.

#### Scenario: A failed proof blocks publication
- **WHEN** the image proof or vulnerability scan fails
- **THEN** the image is not pushed for that architecture

#### Scenario: The published index uses proved digests only
- **WHEN** a main-branch push publishes the index
- **THEN** the index is built from the exact digests proved for `amd64` and `arm64`

#### Scenario: Signing and verification are part of the workflow
- **WHEN** the main branch publishes
- **THEN** cosign signs the per-architecture digests and index, provenance and SBOM attestations are attached, and verification runs

### Requirement: CI also gates tests, replay, coverage, and document quality

CI SHALL run Python 3.13 with hash-locked dependencies, compile and shell syntax checks, tests with coverage at least 75%, the offline evaluation replay, the spec coverage check, a writing-score gate of at least 80, and the threshold-isolation policy. A checkpoint that fails MUST fail the run.

#### Scenario: Coverage below the threshold fails
- **WHEN** test coverage is 74%
- **THEN** the CI run fails

#### Scenario: Thresholds changed with code are rejected
- **WHEN** a pull request changes evaluation thresholds together with scorer or prompt code
- **THEN** the threshold-change policy check fails

#### Scenario: Replay runs offline
- **WHEN** CI runs the evaluation replay
- **THEN** it completes with no network or model call

#### Scenario: The documentation gate is enforced
- **WHEN** the specification document writing score falls below 80
- **THEN** the CI run fails
