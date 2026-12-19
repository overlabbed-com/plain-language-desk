#!/usr/bin/env bash
# The image is the deliverable, so these proofs run against the built image —
# on every architecture it deploys to. The architecture is whatever Docker
# reports on this host; the script asserts nothing about it, it proves the
# image on the host it finds.
#
# Usage: prove-image.sh <image-ref> [port]
# Exits non-zero on the first failed proof, printing the container log.
set -euo pipefail

IMAGE="${1:?usage: prove-image.sh <image-ref> [port]}"
PORT="${2:-8080}"
OVERRIDE_PORT=8099
WAIT_SECONDS="${WAIT_SECONDS:-30}"

arch="$(docker version --format '{{.Server.Arch}}')"
echo "proofs: image=$IMAGE host-arch=$arch"

cleanup() { [ -n "${CID:-}" ] && docker rm -f "$CID" >/dev/null 2>&1 || true; }
trap cleanup EXIT

# Proof 1 — the runtime image has no shell. A working /bin/sh fails the build.
if docker run --rm --entrypoint /bin/sh "$IMAGE" -c 'echo pwned' 2>/dev/null; then
  echo '::error::the runtime image contains a shell'
  exit 1
fi
echo "PASS  no shell: exec refused"

# Proof 1b — the runtime process is actually non-root. A root image fails.
image_user="$(docker inspect --format '{{.Config.User}}' "$IMAGE")"
if [ -z "$image_user" ] || [ "$image_user" = "0" ] || [ "$image_user" = "root" ] || [ "${image_user%%:*}" = "0" ]; then
  echo "::error::the runtime image does not declare a non-root user (Config.User='$image_user')"
  exit 1
fi
uid="$(docker run --rm --entrypoint /usr/bin/python3 "$IMAGE" -c 'import os; print(os.getuid())' 2>/dev/null || true)"
if [ -z "$uid" ] || [ "$uid" = "0" ]; then
  echo "::error::the runtime process runs as root or uid could not be read (uid='$uid')"
  exit 1
fi
echo "PASS  non-root runtime: uid=$uid (image user $image_user)"

wait_for() {  # port, path
  for _ in $(seq 1 "$WAIT_SECONDS"); do
    if curl -fsS "http://localhost:$1$2" >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  echo "::error::$2 did not answer on port $1 within ${WAIT_SECONDS}s"
  docker logs "$CID" 2>&1 | tail -20 || true
  return 1
}

# Proof 2 — the posture the manifest asks for, with a live scoring round-trip.
CID=$(docker run -d --rm --read-only --tmpfs /tmp --cap-drop ALL \
  --security-opt no-new-privileges -e AUTH_TOKEN=proof-token \
  -p "$PORT:$PORT" "$IMAGE")
wait_for "$PORT" /ping
curl -fsS "http://localhost:$PORT/healthz" >/dev/null
unauth="$(curl -sS -o /dev/null -w '%{http_code}' -X POST "http://localhost:$PORT/score" \
  -H 'Content-Type: application/json' -d '{"text":"Short active sentence. You can read it in one pass."}')"
if [ "$unauth" != "401" ]; then
  echo "::error::unauthenticated /score returned $unauth, expected 401"
  docker logs "$CID" 2>&1 | tail -20 || true
  exit 1
fi
curl -fsS -X POST "http://localhost:$PORT/score" \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer proof-token' \
  -d '{"text":"Short active sentence. You can read it in one pass."}' | grep -q '"band"'
echo "PASS  hardened runtime: non-root, read-only root, caps dropped, /score round-trip"
docker rm -f "$CID" >/dev/null
CID=""

# Proof 3 — PORT overrides the listen port, which every runtime contract needs.
CID=$(docker run -d --rm --read-only --tmpfs /tmp --cap-drop ALL \
  --security-opt no-new-privileges -e PORT="$OVERRIDE_PORT" -p "$OVERRIDE_PORT:$OVERRIDE_PORT" "$IMAGE")
wait_for "$OVERRIDE_PORT" /ping
curl -fsS "http://localhost:$OVERRIDE_PORT/healthz" >/dev/null
echo "PASS  PORT override honored on $OVERRIDE_PORT"
docker rm -f "$CID" >/dev/null
CID=""
