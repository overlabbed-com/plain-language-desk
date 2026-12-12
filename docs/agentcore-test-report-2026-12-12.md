# Live test report: WPS/1.4 image on AgentCore Runtime

**2026-12-12 · eu-west-2 · image tag `smoke-2bb357a` · arm64**
GHCR digest `sha256:6d7a7b4838fc…`, ECR digest `sha256:fd025a13f13f…`

## Why this run

The CI proofs now run on both architectures, but they run on GitHub runners, not
on AgentCore's microVMs behind its runtime contract. This run proves the image
that deploys, on the platform that serves it.

The image under test is the first one carrying the WPS/1.4 scorer, and the first
published after the base digests were refreshed.

## How it ran

Two test-mode runtimes, `plain_language_desk_test_score` and
`plain_language_desk_test_improve`, share one minimal role (ECR read plus
CloudWatch logs). Inference went through Bedrock's OpenAI-compatible endpoint
with `openai.gpt-oss-20b-1:0`. Everything was torn down afterwards.

## Results — 8 of 8

```
PASS  health.ping: AgentCore probes /ping internally; runtime reached READY and served every invoke
PASS  score.deterministic_and_discriminating: BAD twice -> 62==62 findings equal=True; clean text -> 100 > 62
PASS  score.shape_and_ruleset_echo: version=WPS/1.4 ruleset=faa-plain-language@1.0.0 bar=80 findings=8 first=WS-01a
PASS  score.machine_format_free: prose 62 == prose+code+table 62
PASS  improve.minimal_mode_improves_monotonically: mode=minimal 62 -> 80 in 1 round(s); improved=True
PASS  improve.full_mode_improves_monotonically: mode=full 62 -> 100 in 1 round(s); improved=True
PASS  surfaces.ruleset_echo_consistent: ruleset faa-plain-language@1.0.0 bar 80 consistent
PASS  mcp.surface: skipped in runtime mode: an AgentCore HTTP runtime routes one path; MCP is proven in local mode
```

## What the run proves

- The container boots and serves on arm64 microVMs, and AgentCore's own probe
  reaches `/ping`.
- The score is deterministic and discriminating on the platform: the same text
  twice gives 62 and 62 with equal findings, while clean text gives 100.
- Machine-necessary formatting still costs nothing: prose with a code block and
  a table scores the same as the prose alone.
- The ruleset echo reports **WPS/1.4**, so the re-vendor is live in the
  published artifact, not only in the repository.
- `/improve` completes a real Bedrock round-trip and is monotonic: 62 to 80 in
  minimal mode, 62 to 100 in full mode, one round each.

## What the run caught

Three defects in the deploy kit, all fixed in the same change:

1. `deploy.sh` passed `ECR_REPO` and `NAME_BASE` to its policy helper through
   `os.environ` without exporting them, so `CREATE_ROLE=1` failed with
   `KeyError: 'ECR_REPO'` and could never have worked as shipped.
2. The recorded Bedrock key procedure was wrong: the OpenAI endpoint rejects an
   IAM `ServicePassword` with `Invalid API Key format: Must start with
   pre-defined prefix`, and AWS CLI 2.43 does not return the long-term key
   field. A short-term key from `aws-bedrock-token-generator` works.
3. `update-agent-runtime` drops the invocation path when
   `--protocol-configuration` is omitted, which reads at first as the image
   having broken.

## Teardown, verified

`teardown.sh` deleted both runtimes and their log groups. A control-plane list
afterwards returned zero runtimes; the role and the temporary API key were
deleted separately, and both log groups recreated by the draining runtime were
deleted on a second pass. The account holds nothing from this run.

## Reproduce

```sh
export AWS_PROFILE=<profile> ACCOUNT_ID=<acct> REGION=eu-west-2 MODE=test
export IMAGE_URI=<acct>.dkr.ecr.$REGION.amazonaws.com/plain-language-desk:<tag>
export CREATE_ROLE=1 CREATE_ECR=1
export INFERENCE_BASE_URL=https://bedrock-runtime.$REGION.amazonaws.com/openai/v1
export INFERENCE_MODEL=openai.gpt-oss-20b-1:0
export INFERENCE_API_KEY="$(python3 -c 'from aws_bedrock_token_generator import provide_token; print(provide_token(region="eu-west-2"))')"
./deploy.sh
./smoke.py --runtime-score <arn> --runtime-improve <arn> --region eu-west-2 --profile <profile>
MODE=test ./teardown.sh
```
