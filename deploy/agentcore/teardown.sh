#!/usr/bin/env bash
# Remove only the exact two runtimes deployed for NAME_BASE, their log groups,
# and optionally the role created by deploy.sh.
set -euo pipefail
AWS="${AWS:-aws}"
MODE="${MODE:-test}"
case "$MODE" in test|prod) ;; *) echo "MODE must be test or prod" >&2; exit 1;; esac
: "${REGION:?}"
DEFAULT_BASE="plain_language_desk"
[ "$MODE" = "test" ] && DEFAULT_BASE="plain_language_desk_test"
NAME_BASE="${NAME_BASE:-$DEFAULT_BASE}"
if [[ ! "$NAME_BASE" =~ ^[a-zA-Z][a-zA-Z0-9_]{0,38}$ ]]; then
  echo "NAME_BASE must match [a-zA-Z][a-zA-Z0-9_]{0,38}" >&2; exit 1
fi
if [ "$MODE" != "test" ] && [ "${FORCE:-0}" != "1" ]; then
  echo "refusing to delete MODE=$MODE resources; set FORCE=1 if you really mean it" >&2
  exit 1
fi
"$AWS" --version | grep -q "aws-cli/2" || { echo "AWS CLI v2 required" >&2; exit 1; }

TMP_FILE="$(mktemp "${TMPDIR:-/tmp}/pld-teardown.XXXXXX")"
cleanup() { find "$TMP_FILE" -type f -delete 2>/dev/null || true; }
trap cleanup EXIT

"$AWS" bedrock-agentcore-control list-agent-runtimes --region "$REGION" --no-cli-pager --output json \
  | P_BASE="$NAME_BASE" python3 -c '
import json, os, re, sys
data = json.load(sys.stdin)
base = os.environ["P_BASE"]
targets = {base + "_score", base + "_improve"}
pattern = re.compile(r"^" + re.escape(base) + r"_(?:score|improve)(?:-[A-Za-z0-9]+)?$")
for item in data.get("agentRuntimes") or data.get("items") or []:
    ident = item.get("agentRuntimeId", "")
    name = item.get("agentRuntimeName", "")
    if name in targets or pattern.match(name) or pattern.match(ident):
        print(ident + "\t" + (name or ident))
' > "$TMP_FILE"

if [ ! -s "$TMP_FILE" ]; then
  echo "no exact runtimes found for ${NAME_BASE}_score and ${NAME_BASE}_improve"
else
  while IFS=$'\t' read -r ID NAME; do
    [ -z "$ID" ] && continue
    out=$("$AWS" bedrock-agentcore-control delete-agent-runtime --agent-runtime-id "$ID" \
      --region "$REGION" --no-cli-pager 2>&1) || { echo "DELETE FAILED for $ID: $out" >&2; exit 1; }
    echo "delete requested: $ID ($NAME)"
  done < "$TMP_FILE"
  # Wait until both runtimes are gone before removing their log groups.
  for _ in $(seq 1 20); do
    remaining=$("$AWS" bedrock-agentcore-control list-agent-runtimes --region "$REGION" --no-cli-pager --output json \
      | P_BASE="$NAME_BASE" python3 -c '
import json, os, sys
data = json.load(sys.stdin)
base = os.environ["P_BASE"]
targets = {base + "_score", base + "_improve"}
import re
pattern = re.compile(r"^" + re.escape(base) + r"_(?:score|improve)(?:-[A-Za-z0-9]+)?$")
print(sum(1 for item in (data.get("agentRuntimes") or data.get("items") or []) if item.get("agentRuntimeName") in targets or pattern.match(item.get("agentRuntimeName", "")) or pattern.match(item.get("agentRuntimeId", ""))))
')
    [ "$remaining" = "0" ] && break
    sleep 3
  done
  # Log groups can be recreated by a draining runtime; do two exact-name passes.
  for pass in 1 2; do
    while IFS=$'\t' read -r ID NAME; do
      [ -z "$ID" ] && continue
      LG="/aws/bedrock-agentcore/runtimes/${ID}-DEFAULT"
      "$AWS" logs delete-log-group --log-group-name "$LG" --region "$REGION" >/dev/null 2>&1 \
        && echo "deleted log group $LG" || echo "log group $LG absent or already gone"
    done < "$TMP_FILE"
    [ "$pass" = "1" ] && sleep 2
  done
fi

if [ "${CREATE_ROLE:-0}" = "1" ]; then
  ROLE_NAME="${ROLE_NAME:-${NAME_BASE}-role}"
  "$AWS" iam delete-role-policy --role-name "$ROLE_NAME" --policy-name ecr-logs-minimal 2>/dev/null || true
  "$AWS" iam delete-role --role-name "$ROLE_NAME" 2>/dev/null && echo "deleted role $ROLE_NAME" || echo "role $ROLE_NAME absent"
fi
echo "teardown done — verify list-agent-runtimes returns no ${NAME_BASE}_score or ${NAME_BASE}_improve"
