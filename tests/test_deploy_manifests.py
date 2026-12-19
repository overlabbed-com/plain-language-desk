"""Deployment kits, scripts, and proof checks remain complete and safe."""

import json
import os
import stat
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
K8S = ROOT / "deploy" / "k8s"


def _docs(path):
    return list(yaml.safe_load_all(path.read_text()))


def test_kustomization_includes_namespace_and_pdb():
    kustom = yaml.safe_load((K8S / "kustomization.yaml").read_text())
    resources = set(kustom["resources"])
    assert {"namespace.yaml", "pdb.yaml", "deployment.yaml", "networkpolicy.yaml", "ingress.yaml"} <= resources
    assert any(doc and doc.get("kind") == "Namespace" for doc in _docs(K8S / "namespace.yaml"))
    pdb = yaml.safe_load((K8S / "pdb.yaml").read_text())
    assert pdb["kind"] == "PodDisruptionBudget"


def test_deployment_uses_readiness_auth_and_non_latest_image():
    dep = yaml.safe_load((K8S / "deployment.yaml").read_text())
    assert ":latest" not in dep["spec"]["template"]["spec"]["containers"][0]["image"]
    assert dep["spec"]["replicas"] >= 2
    assert dep["spec"]["strategy"]["type"] == "RollingUpdate"
    pod = dep["spec"]["template"]["spec"]
    assert pod["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault"
    assert pod["securityContext"]["runAsNonRoot"] is True
    container = pod["containers"][0]
    env = {item["name"]: item for item in container["env"]}
    assert env["AUTH_TOKEN"]["valueFrom"]["secretKeyRef"]["optional"] is False
    assert container["readinessProbe"]["httpGet"]["path"] == "/readyz"
    assert container["livenessProbe"]["httpGet"]["path"] == "/healthz"
    limits = container["resources"]["limits"]
    assert "cpu" in limits and "memory" in limits
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    assert "ALL" in container["securityContext"]["capabilities"]["drop"]


def test_configmap_has_no_retired_alias_or_placeholder():
    cfg = yaml.safe_load((K8S / "configmap.yaml").read_text())
    data = cfg["data"]
    assert "glm-5.3-flash" not in str(data)
    assert "INFERENCE_BASE_URL" not in data
    assert "INFERENCE_MODEL" not in data


def test_network_policy_allows_explicit_ingress_and_https_egress():
    docs = _docs(K8S / "networkpolicy.yaml")
    egress = next(d for d in docs if d["metadata"]["name"].endswith("egress"))
    ports = {entry["port"] for rule in egress["spec"]["egress"] for entry in rule.get("ports", [])}
    assert 443 in ports and 80 not in ports


def test_agentcore_scripts_are_safe_and_forward_auth():
    deploy = (ROOT / "deploy" / "agentcore" / "deploy.sh").read_text()
    teardown = (ROOT / "deploy" / "agentcore" / "teardown.sh").read_text()
    prove = (ROOT / "scripts" / "prove-image.sh").read_text()
    smoke = (ROOT / "deploy" / "agentcore" / "smoke.py").read_text()
    assert "AUTH_TOKEN" in deploy and "--cli-input-json" in deploy
    assert "AGENTCORE_AUTH_MODE" in deploy
    for script in ("deploy.sh", "teardown.sh", "invoke.sh"):
        subprocess.run(["bash", "-n", str(ROOT / "deploy" / "agentcore" / script)], check=True)
    subprocess.run(["bash", "-n", str(ROOT / "scripts" / "prove-image.sh")], check=True)
    assert "startswith" not in teardown
    assert "set -euo pipefail" in teardown
    assert "os.getuid" in prove or "docker inspect" in prove
    assert "--auth-token" in smoke


def test_teardown_deletes_only_exact_runtime_names(tmp_path):
    log = tmp_path / "calls.log"
    state = tmp_path / "state.json"
    state.write_text(
        json.dumps({"agentRuntimes": [
            {"agentRuntimeId": "plain_language_desk_test_score-abc123", "agentRuntimeName": "plain_language_desk_test_score"},
            {"agentRuntimeId": "plain_language_desk_test_improve-def456", "agentRuntimeName": "plain_language_desk_test_improve"},
            {"agentRuntimeId": "plain_language_desk_test_score_extra-999", "agentRuntimeName": "plain_language_desk_test_score_extra"},
            {"agentRuntimeId": "other_score-000", "agentRuntimeName": "other_score"},
        ]})
    )
    fake = tmp_path / "aws"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "args = sys.argv[1:]\n"
        f"open({str(log)!r}, 'a').write(' '.join(args) + '\\n')\n"
        "if args and args[0] == '--version':\n"
        "    print('aws-cli/2.44.5'); sys.exit(0)\n"
        f"state_path = {str(state)!r}\n"
        "data = json.loads(open(state_path).read())\n"
        "if len(args) > 1 and args[1] == 'list-agent-runtimes':\n"
        "    print(json.dumps(data)); sys.exit(0)\n"
        "if len(args) > 1 and args[1] == 'delete-agent-runtime':\n"
        "    ident = args[args.index('--agent-runtime-id') + 1]\n"
        "    data['agentRuntimes'] = [i for i in data['agentRuntimes'] if i['agentRuntimeId'] != ident]\n"
        "    open(state_path, 'w').write(json.dumps(data)); sys.exit(0)\n"
        "if len(args) > 1 and args[1] == 'delete-log-group':\n"
        "    sys.exit(0)\n"
        "sys.exit(0)\n"
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    env = dict(os.environ)
    env.update({"AWS": str(fake), "MODE": "test", "REGION": "eu-west-2",
                "NAME_BASE": "plain_language_desk_test", "TMPDIR": str(tmp_path)})
    proc = subprocess.run(["bash", str(ROOT / "deploy" / "agentcore" / "teardown.sh")],
                          env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    calls = log.read_text()
    assert "plain_language_desk_test_score-abc123" in calls
    assert "plain_language_desk_test_improve-def456" in calls
    assert "plain_language_desk_test_score_extra-999" not in calls
    assert "other_score-000" not in calls
    assert "logs delete-log-group" in calls


def test_ingress_enforces_shared_rate_and_connection_limits():
    ingress = yaml.safe_load((K8S / "ingress.yaml").read_text())
    annotations = ingress["metadata"]["annotations"]
    assert annotations["nginx.ingress.kubernetes.io/limit-rpm"] == "300"
    assert annotations["nginx.ingress.kubernetes.io/limit-connections"] == "20"
    assert ingress["spec"]["ingressClassName"] == "nginx"
    backend = ingress["spec"]["rules"][0]["http"]["paths"][0]["backend"]["service"]
    assert backend["name"] == "plain-language-desk"
    assert backend["port"]["name"] == "http"


def test_kyverno_policy_verifies_image_signature_identity():
    policy = yaml.safe_load((K8S / "kyverno-verify-image.yaml").read_text())
    assert policy["kind"] == "ClusterPolicy"
    rule = policy["spec"]["rules"][0]
    verify = rule["verifyImages"][0]
    assert "ghcr.io/overlabbed-com/plain-language-desk*" in verify["imageReferences"]
    keyless = verify["attestors"][0]["entries"][0]["keyless"]
    assert keyless["subject"].endswith("/.github/workflows/ci.yml@refs/heads/main")
    assert keyless["issuer"] == "https://token.actions.githubusercontent.com"


def test_ci_wires_signing_provenance_and_admission_verification():
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())
    raw = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    for job_name in ("image", "image-arm64", "publish"):
        permissions = workflow["jobs"][job_name]["permissions"]
        assert permissions["id-token"] == "write"
        assert permissions["attestations"] == "write"
    assert raw.count("sigstore/cosign-installer@881c63bd87e38389154debd8331404ce7ca8a3ab") == 3
    assert raw.count("actions/attest-build-provenance@9d57eef8c06cd9d6b433effeeb7a6a77b3ff94ad") == 3
    assert "cosign sign --yes" in raw
    assert "cosign attest --yes --predicate sbom.cdx.json --type cyclonedx" in raw
    assert "cosign attest --yes --predicate sbom-arm64.cdx.json --type cyclonedx" in raw
    assert "scripts/verify-image.sh" in raw
    assert '"$REPO@$AMD64" "$REPO@$ARM64"' in raw


def _fake_verify_tools(tmp_path, cosign_exit=0):
    log = tmp_path / "verify.log"
    for name, body in (
        ("cosign", f"#!/usr/bin/env bash\necho cosign \"$@\" >> {log}\nexit {cosign_exit}\n"),
        ("gh", f"#!/usr/bin/env bash\necho gh \"$@\" >> {log}\nexit 0\n"),
    ):
        path = tmp_path / name
        path.write_text(body)
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return log


def test_verify_image_script_checks_signature_provenance_and_sbom(tmp_path):
    log = _fake_verify_tools(tmp_path)
    env = dict(os.environ)
    env.update({"PATH": f"{tmp_path}:{env.get('PATH', '')}",
                "GITHUB_REPOSITORY": "example/plain-language-desk"})
    image = "ghcr.io/example/plain-language-desk@sha256:" + "a" * 64
    proc = subprocess.run(["bash", str(ROOT / "scripts" / "verify-image.sh"), "--require-sbom", image],
                          env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    calls = log.read_text()
    assert "cosign verify --certificate-identity-regexp" in calls
    assert "cosign verify-attestation --type cyclonedx" in calls
    assert "gh attestation verify oci://" in calls
    assert "--signer-workflow example/plain-language-desk/.github/workflows/ci.yml" in calls
    assert "--bundle-from-oci" in calls
    assert "PASS  signature" in proc.stdout and "PASS  provenance" in proc.stdout
    assert "PASS  cyclonedx SBOM attestation" in proc.stdout


def test_verify_image_script_fails_on_bad_signature_and_tag(tmp_path):
    log = _fake_verify_tools(tmp_path, cosign_exit=1)
    env = dict(os.environ)
    env.update({"PATH": f"{tmp_path}:{env.get('PATH', '')}"})
    image = "ghcr.io/example/plain-language-desk@sha256:" + "b" * 64
    proc = subprocess.run(["bash", str(ROOT / "scripts" / "verify-image.sh"), image],
                          env=env, capture_output=True, text=True)
    assert proc.returncode != 0
    assert "PASS" not in proc.stdout
    tag = subprocess.run(["bash", str(ROOT / "scripts" / "verify-image.sh"), "ghcr.io/example/x:latest"],
                         env=env, capture_output=True, text=True)
    assert tag.returncode == 2
    assert "pinned by sha256" in tag.stderr


def _fake_aws(tmp_path):
    log = tmp_path / "aws.log"
    capture = tmp_path / "inputs.jsonl"
    fake = tmp_path / "aws"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "args = sys.argv[1:]\n"
        f"open({str(log)!r}, 'a').write(' '.join(args) + '\\n')\n"
        "if args and args[0] == '--version':\n"
        "    print('aws-cli/2.44.5'); sys.exit(0)\n"
        "if len(args) > 1 and args[1] == 'create-agent-runtime':\n"
        "    path = args[args.index('--cli-input-json') + 1].removeprefix('file://')\n"
        f"    open({str(capture)!r}, 'a').write(open(path).read() + '\\n')\n"
        "    print(json.dumps({'agentRuntimeId': 'runtime-123'})); sys.exit(0)\n"
        "if len(args) > 1 and args[1] == 'get-agent-runtime':\n"
        "    print(json.dumps({'status': 'READY'})); sys.exit(0)\n"
        "sys.exit(0)\n"
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    return fake, log, capture


def _run_deploy(tmp_path, extra):
    fake, log, capture = _fake_aws(tmp_path)
    env = dict(os.environ)
    for key in ("AUTH_TOKEN", "AUTH_TOKENS", "ALLOW_ANONYMOUS", "AGENTCORE_AUTH_MODE"):
        env.pop(key, None)
    env.update({"ACCOUNT_ID": "123456789012", "REGION": "eu-west-2",
                "IMAGE_URI": "123456789012.dkr.ecr.eu-west-2.amazonaws.com/pld:1",
                "RUNTIME_ROLE_ARN": "arn:aws:iam::123456789012:role/pld",
                "AWS": str(fake), "TMPDIR": str(tmp_path)})
    env.update(extra)
    proc = subprocess.run(["bash", str(ROOT / "deploy" / "agentcore" / "deploy.sh")],
                          env=env, capture_output=True, text=True)
    return proc, log, capture


def test_deploy_default_iam_mode_works_without_app_token(tmp_path):
    proc, log, capture = _run_deploy(tmp_path, {})
    assert proc.returncode == 0, proc.stderr
    payloads = [json.loads(line) for line in capture.read_text().splitlines()]
    assert len(payloads) == 2
    for payload in payloads:
        env = payload["environmentVariables"]
        assert env["ALLOW_ANONYMOUS"] == "1"
        assert "AUTH_TOKEN" not in env and "AUTH_TOKENS" not in env
    assert "AUTH_TOKEN" not in log.read_text()


def test_deploy_iam_rejects_app_tokens_and_app_mode_requires_and_forwarders(tmp_path):
    # IAM mode refuses conflicting app tokens before any AWS call.
    iam = tmp_path / "iam"; iam.mkdir()
    proc, log, capture = _run_deploy(iam, {"AUTH_TOKEN": "secret-token"})
    assert proc.returncode != 0
    assert "AGENTCORE_AUTH_MODE=iam" in proc.stderr
    assert not log.exists()
    # App mode requires a token and forwards it without ALLOW_ANONYMOUS.
    missing = tmp_path / "missing"; missing.mkdir()
    proc, _, _ = _run_deploy(missing, {"AGENTCORE_AUTH_MODE": "app"})
    assert proc.returncode != 0 and "requires AUTH_TOKEN" in proc.stderr
    app = tmp_path / "app"; app.mkdir()
    proc, log, capture = _run_deploy(app, {"AGENTCORE_AUTH_MODE": "app", "AUTH_TOKEN": "secret-token"})
    assert proc.returncode == 0, proc.stderr
    assert "secret-token" not in log.read_text()
    payloads = [json.loads(line) for line in capture.read_text().splitlines()]
    assert len(payloads) == 2
    for payload in payloads:
        env = payload["environmentVariables"]
        assert env["AUTH_TOKEN"] == "secret-token"
        assert "ALLOW_ANONYMOUS" not in env
