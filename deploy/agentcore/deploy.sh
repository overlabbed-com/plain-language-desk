#!/usr/bin/env bash
# Deploy plain-language-desk to Amazon Bedrock AgentCore Runtime.
# Two runtimes share one image and one role: /score and /improve are separate routes.
set -euo pipefail

: "${ACCOUNT_ID:?}" "${REGION:?}" "${IMAGE_URI:?}"
MODE="${MODE:-test}"
case "$MODE" in test|prod) ;; *) echo "MODE must be test or prod" >&2; exit 1;; esac
DEFAULT_BASE="plain_language_desk"
[ "$MODE" = "test" ] && DEFAULT_BASE="plain_language_desk_test"
NAME_BASE="${NAME_BASE:-$DEFAULT_BASE}"
if [[ ! "$NAME_BASE" =~ ^[a-zA-Z][a-zA-Z0-9_]{0,38}$ ]]; then
  echo "NAME_BASE must match [a-zA-Z][a-zA-Z0-9_]{0,38}" >&2; exit 1
fi

NETWORK_MODE="${NETWORK_MODE:-PUBLIC}"
if [ "$NETWORK_MODE" != "PUBLIC" ]; then
  echo "NETWORK_MODE=$NETWORK_MODE is not implemented by this kit; use PUBLIC or configure the runtime network manually" >&2
  exit 1
fi
# AgentCore Runtime gates InvokeAgentRuntime with AWS IAM (SigV4) by default.
# The stock AWS CLI can sign those requests but cannot add an application
# bearer header. In the default IAM mode the container therefore trusts the
# AgentCore boundary and the CLI works without an extra header. App mode is for
# a caller that can add Authorization through a platform authorizer or proxy.
AUTH_MODE="${AGENTCORE_AUTH_MODE:-iam}"
case "$AUTH_MODE" in
  iam)
    if [ -n "${AUTH_TOKEN:-}" ] || [ -n "${AUTH_TOKENS:-}" ]; then
      echo "AGENTCORE_AUTH_MODE=iam uses AgentCore IAM authorization; unset AUTH_TOKEN/AUTH_TOKENS or set AGENTCORE_AUTH_MODE=app with a header-capable invoke route" >&2
      exit 1
    fi
    ;;
  app)
    if [ -z "${AUTH_TOKEN:-}" ] && [ -z "${AUTH_TOKENS:-}" ]; then
      echo "AGENTCORE_AUTH_MODE=app requires AUTH_TOKEN or AUTH_TOKENS" >&2
      exit 1
    fi
    ;;
  *) echo "AGENTCORE_AUTH_MODE must be iam or app" >&2; exit 1 ;;
esac
export AGENTCORE_AUTH_MODE="$AUTH_MODE"

ECR_REPO="${IMAGE_URI##*/}"; ECR_REPO="${ECR_REPO%%:*}"
export NAME_BASE ECR_REPO
AWS="${AWS:-aws}"
"$AWS" --version | grep -q "aws-cli/2" || { echo "AWS CLI v2 required" >&2; exit 1; }

ENV_JSON=$(python3 - <<'PY'
import json, os
keys = [
    "INFERENCE_BASE_URL", "INFERENCE_MODEL", "INFERENCE_API_KEY", "INFERENCE_EXTRA_JSON",
    "INFERENCE_TIMEOUT", "INFERENCE_MAX_RETRIES", "INFERENCE_MAX_TOKENS",
    "BAR", "MAX_ROUNDS", "RULESET_PATH", "SCORER_TIMEOUT",
    "LOG_LEVEL", "IMPROVE_DEADLINE", "ALLOW_SCORE_ONLY", "ALLOW_INSECURE_INFERENCE",
    "RATE_LIMIT_PER_MINUTE", "MAX_CONCURRENT_SCORES", "MAX_CONCURRENT_MODEL_CALLS",
    "CONCURRENCY_QUEUE_TIMEOUT", "BATCH_MAX_DOCUMENTS", "BUNDLE_TRUSTED_KEYS",
    "ENABLE_UI",
]
env = {key: os.environ[key] for key in keys if os.environ.get(key) not in (None, "")}
if os.environ["AGENTCORE_AUTH_MODE"] == "iam":
    env["ALLOW_ANONYMOUS"] = "1"
else:
    for key in ("AUTH_TOKEN", "AUTH_TOKENS"):
        if os.environ.get(key):
            env[key] = os.environ[key]
print(json.dumps(env))
PY
)

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/pld-deploy.XXXXXX")"
chmod 700 "$TMP_DIR"
cleanup() { find "$TMP_DIR" -type f -delete 2>/dev/null || true; rmdir "$TMP_DIR" 2>/dev/null || true; }
trap cleanup EXIT
printf '%s' "$ENV_JSON" > "$TMP_DIR/env.json"
chmod 600 "$TMP_DIR/env.json"
unset ENV_JSON

if [ "${CREATE_ECR:-0}" = "1" ]; then
  "$AWS" ecr describe-repositories --repository-names "$ECR_REPO" --region "$REGION" >/dev/null 2>&1 \
    || "$AWS" ecr create-repository --repository-name "$ECR_REPO" --region "$REGION" >/dev/null \
    && echo "ECR repository ready: $ECR_REPO"
fi

if [ "${CREATE_ROLE:-0}" = "1" ]; then
  ROLE_NAME="${ROLE_NAME:-${NAME_BASE}-role}"
  "$AWS" iam create-role --role-name "$ROLE_NAME" \
    --assume-role-policy-document file://"$(dirname "$0")"/iam-trust.json 2>/dev/null || true
  POLICY_FILE="$TMP_DIR/runtime-policy.json"
  python3 - "$POLICY_FILE" "$ACCOUNT_ID" "$REGION" "$ECR_REPO" "$NAME_BASE" <<'PY'
import json, sys
out, account, region, repo, base = sys.argv[1:]
policy = {"Version": "2012-10-17", "Statement": [
    {"Effect": "Allow", "Action": "ecr:GetAuthorizationToken", "Resource": "*"},
    {"Effect": "Allow", "Action": ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"],
     "Resource": f"arn:aws:ecr:{region}:{account}:repository/{repo}"},
    {"Effect": "Allow", "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"],
     "Resource": f"arn:aws:logs:{region}:{account}:log-group:/aws/bedrock-agentcore/runtimes/{base}_*"},
]}
open(out, "w", encoding="utf-8").write(json.dumps(policy))
PY
  chmod 600 "$POLICY_FILE"
  "$AWS" iam put-role-policy --role-name "$ROLE_NAME" --policy-name ecr-logs-minimal \
    --policy-document "file://$POLICY_FILE"
  RUNTIME_ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/${ROLE_NAME}"
fi
: "${RUNTIME_ROLE_ARN:?set RUNTIME_ROLE_ARN or CREATE_ROLE=1}"

create_runtime() {
  local ID="${NAME_BASE}_${1}" attempt out input_file
  input_file="$TMP_DIR/create-${1}.json"
  python3 - "$input_file" "$ID" "$IMAGE_URI" "$RUNTIME_ROLE_ARN" "$NETWORK_MODE" "$2" "$MODE" "$TMP_DIR/env.json" <<'PY'
import json, sys
out, name, image, role, network, path, mode, env_file = sys.argv[1:]
payload = {
    "agentRuntimeName": name,
    "agentRuntimeArtifact": {"containerConfiguration": {"containerUri": image}},
    "roleArn": role,
    "networkConfiguration": {"networkMode": network},
    "protocolConfiguration": {"serverProtocol": "HTTP", "port": 8080, "path": path},
    "description": f"plain-language-desk ({mode})",
    "tags": {"project": "plain-language-desk", "env": mode},
    "environmentVariables": json.loads(open(env_file, encoding="utf-8").read()),
}
# authorizerConfiguration is omitted: AgentCore Runtime applies AWS_IAM
# inbound authorization, so InvokeAgentRuntime requires a signed AWS identity.
open(out, "w", encoding="utf-8").write(json.dumps(payload))
PY
  chmod 600 "$input_file"
  for attempt in 1 2 3 4 5; do
    if out=$("$AWS" bedrock-agentcore-control create-agent-runtime \
      --cli-input-json "file://$input_file" \
      --region "$REGION" --output json --no-cli-pager 2>&1); then
      printf '%s\n' "$out" | python3 -c 'import sys,json;d=json.load(sys.stdin);print(d["agentRuntimeId"])'
      return 0
    fi
    case "$out" in
      *"Role validation failed"*)
        echo "role not assumable yet (attempt $attempt of 5); retrying" >&2
        sleep 10 ;;
      *) echo "$out" >&2; return 1 ;;
    esac
  done
  echo "create-agent-runtime kept failing role validation after 5 attempts" >&2
  return 1
}

wait_ready() {
  local id="$1" st
  for _ in $(seq 1 40); do
    st=$("$AWS" bedrock-agentcore-control get-agent-runtime --agent-runtime-id "$id" \
      --region "$REGION" --output json --no-cli-pager 2>/dev/null \
      | python3 -c 'import sys,json;print(json.load(sys.stdin).get("status","?"))' 2>/dev/null || echo "?")
    [ "$st" = "READY" ] && { echo "$id READY"; return 0; }
    [ "$st" = "CREATE_FAILED" ] && { echo "$id CREATE_FAILED" >&2; return 1; }
    sleep 15
  done
  echo "$id not READY after timeout" >&2; return 1
}

SCORE_ID=$(create_runtime score /score)
IMPROVE_ID=$(create_runtime improve /improve)
wait_ready "$SCORE_ID"
wait_ready "$IMPROVE_ID"
echo "MODE=$MODE NAME_BASE=$NAME_BASE"
echo "export PLD_SCORE_RUNTIME=$SCORE_ID"
echo "export PLD_IMPROVE_RUNTIME=$IMPROVE_ID"
if [ "$MODE" = "test" ]; then
  echo "test deploy — when done: MODE=test NAME_BASE=$NAME_BASE ./teardown.sh"
else
  echo "prod deploy left running — verify with: ./smoke.py --runtime-score <score-arn> --runtime-improve <improve-arn>"
fi
