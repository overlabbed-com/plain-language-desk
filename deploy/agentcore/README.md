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
export AGENTCORE_AUTH_MODE=iam
export INFERENCE_BASE_URL=https://bedrock-runtime.eu-west-2.amazonaws.com/openai/v1
export INFERENCE_MODEL=openai.gpt-oss-20b-1:0
export INFERENCE_API_KEY='<short-term-bedrock-key>'
export INFERENCE_EXTRA_JSON='{"reasoning_effort":"low"}'
./deploy.sh
```

`deploy.sh` forwards every supported environment setting. It builds each
create request in a private temporary JSON file (`--cli-input-json`) so
secrets do not appear in process arguments. The temporary directory is
removed on exit. It implements `NETWORK_MODE=PUBLIC` only; configure a
private network mode manually if your policy requires it.

## Authentication modes

The default mode is `AGENTCORE_AUTH_MODE=iam`. AgentCore Runtime's default
inbound authorizer is AWS IAM: `InvokeAgentRuntime` requires a SigV4-signed
AWS identity with the `bedrock-agentcore:InvokeAgentRuntime` permission. The
stock AWS CLI signs that request. In this mode the container sets
`ALLOW_ANONYMOUS=1` because the AgentCore boundary is the gate; `deploy.sh`
refuses to combine IAM mode with `AUTH_TOKEN` or `AUTH_TOKENS`. `invoke.sh`
and `smoke.py` use the CLI and need no application bearer header.

`AGENTCORE_AUTH_MODE=app` is for a runtime reached through a platform
authorizer or proxy that adds an application `Authorization` header. It
requires `AUTH_TOKEN` or `AUTH_TOKENS`, forwards the token into the runtime,
and does not set `ALLOW_ANONYMOUS`. The stock AWS CLI cannot add that header
in this mode, so use the proxy or header-capable invoke route.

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
and JSON payload. Against an IAM-mode AgentCore runtime, use the normal AWS
CLI credentials:

```sh
./smoke.py --runtime-score "$PLD_SCORE_RUNTIME" --runtime-improve "$PLD_IMPROVE_RUNTIME" --region eu-west-2
```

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
