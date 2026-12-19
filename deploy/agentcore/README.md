# Deploying plain-language-desk to Amazon Bedrock AgentCore Runtime

The same arm64 image runs on AgentCore Runtime. AgentCore forwards one path
per runtime, so this kit creates two runtimes: one for `/score` and one for
`/improve`. Each runtime uses port 8080 and answers `/ping`.

## Deploy

Set `MODE=test` (default) or `MODE=prod`. Test names use the
`plain_language_desk_test` base. Production names use `plain_language_desk`.
`teardown.sh` refuses production resources unless `FORCE=1`.

```sh
export MODE=prod
export ACCOUNT_ID=123456789012 REGION=eu-west-2
export IMAGE_URI=$ACCOUNT_ID.dkr.ecr.$REGION.amazonaws.com/plain-language-desk:<digest-or-tag>
export CREATE_ROLE=1 CREATE_ECR=1
export AUTH_TOKEN='<long-random-token>'
export INFERENCE_BASE_URL=https://bedrock-runtime.eu-west-2.amazonaws.com/openai/v1
export INFERENCE_MODEL=openai.gpt-oss-20b-1:0
export INFERENCE_API_KEY='<short-term-bedrock-key>'
export INFERENCE_EXTRA_JSON='{"reasoning_effort":"low"}'
./deploy.sh
```

`deploy.sh` forwards every supported environment setting. It includes
`AUTH_TOKEN` even when no inference endpoint is configured, so a score-only
runtime still works. It builds each create request in a private temporary
JSON file (`--cli-input-json`) so secrets do not appear in process arguments.
The temporary directory is removed on exit.

A `PUBLIC` runtime without `AUTH_TOKEN`, `AUTH_TOKENS`, or an explicit
`ALLOW_ANONYMOUS=1` is refused. This kit implements `NETWORK_MODE=PUBLIC`
only; configure a private network mode manually if your policy requires it.

The runtime name base must match `[a-zA-Z][a-zA-Z0-9_]{0,38}`. AgentCore
forwards every invoke to one configured path, so the kit creates exactly two
runtimes suffixed `_score` and `_improve`.

## Inference backend notes

- Bedrock OpenAI-compatible endpoint:
  `https://bedrock-runtime.<region>.amazonaws.com/openai/v1`.
- Use a short-term key from `aws-bedrock-token-generator`. A long-term key
  from the console also works when sent as a bearer token. The IAM
  `ServicePassword` from `create-service-specific-credential` is not the
  bearer value the OpenAI endpoint accepts.
- `openai.gpt-oss-20b-1:0` and `openai.gpt-oss-120b-1:0` support the chat
  completions API in the verified eu-west-2 region. Check current model
  support before choosing an id.
- Reasoning models may return a leading reasoning block in `content`. The
  service strips it before scoring and ignores provider reasoning fields.
- Keep `INFERENCE_EXTRA_JSON` free of reserved keys (`model`, `messages`,
  `stream`, `tools`, `tool_choice`, `n`). The service rejects them at startup.

## Test

Against a local container or development server with auth enabled:

```sh
AUTH_TOKEN='<token>' ./smoke.py --local http://localhost:8080 --auth-token '<token>'
```

`smoke.py` sends the bearer token for local checks and reads the bar from the
response instead of hardcoding 80. `invoke.sh` takes a runtime ARN, region,
and JSON payload.

**Known AgentCore CLI limit:** `aws bedrock-agentcore invoke-agent-runtime`
does not expose a custom request-header option. An application-level
`AUTH_TOKEN` therefore cannot be sent through that CLI path. Use a platform
authorizer or a header-capable invocation route for auth-enabled AgentCore
runtimes. The deploy kit still forwards `AUTH_TOKEN` because the service and
deployment contract require it; do not assume the stock CLI smoke path can
authenticate with only an app bearer token.

## Teardown

```sh
MODE=test REGION=eu-west-2 ./teardown.sh
```

Teardown matches exactly `<NAME_BASE>_score` and `<NAME_BASE>_improve`
(including their runtime id suffix). It does not use broad prefix or
substring matches. It waits for runtime deletion, removes the exact log
group names, and runs a second log-group pass for groups that a draining
runtime recreates. Set `CREATE_ROLE=1` to also remove the deploy-created
role policy and role.

## Lessons recorded

- AgentCore Runtime in eu-west-2 is arm64-only. The image is multi-arch and
  each architecture is proved natively before publish.
- An AgentCore HTTP runtime forwards all invokes to one path. Two runtimes
  are required for `/score` and `/improve`.
- The AWS CLI needs `--cli-binary-format raw-in-base64-out` for payloads.
- Runtime names cannot contain hyphens and must be at most 48 characters.
  Session ids must be at least 32 characters.
- Updating a runtime resets fields omitted from the update call. Pass the
  artifact, role, network configuration, protocol configuration, and
  environment together, then rerun the smoke test.
- Deleting a runtime requires its full id. The teardown script resolves
  exact names to full ids before deleting and checks the resulting list.
