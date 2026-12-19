#!/usr/bin/env bash
# Verify a release image by digest: keyless signature, GitHub build provenance,
# and optionally the cosign SBOM attestation attached by CI.
set -euo pipefail
REQUIRE_SBOM=0
if [ "${1:-}" = "--require-sbom" ]; then REQUIRE_SBOM=1; shift; fi
IMAGE="${1:?usage: verify-image.sh [--require-sbom] <image@sha256:digest>}"
case "$IMAGE" in
  *@sha256:*) ;;
  *) echo "image reference must be pinned by sha256 digest: $IMAGE" >&2; exit 2 ;;
esac
PROJECT="${GITHUB_REPOSITORY:-overlabbed-com/plain-language-desk}"
IDENTITY="${CERT_IDENTITY_REGEXP:-^https://github.com/${PROJECT}/.github/workflows/ci.yml@refs/heads/main$}"
ISSUER="${CERT_ISSUER:-https://token.actions.githubusercontent.com}"
command -v cosign >/dev/null || { echo "cosign is required" >&2; exit 1; }
command -v gh >/dev/null || { echo "gh is required" >&2; exit 1; }

cosign verify --certificate-identity-regexp "$IDENTITY" \
  --certificate-oidc-issuer "$ISSUER" "$IMAGE" >/dev/null
echo "PASS  signature $IMAGE"

gh attestation verify "oci://$IMAGE" --repo "$PROJECT" \
  --signer-workflow "${PROJECT}/.github/workflows/ci.yml" \
  --bundle-from-oci >/dev/null
echo "PASS  provenance $IMAGE"

if [ "$REQUIRE_SBOM" = "1" ]; then
  cosign verify-attestation --type cyclonedx \
    --certificate-identity-regexp "$IDENTITY" \
    --certificate-oidc-issuer "$ISSUER" "$IMAGE" >/dev/null
  echo "PASS  cyclonedx SBOM attestation $IMAGE"
fi
