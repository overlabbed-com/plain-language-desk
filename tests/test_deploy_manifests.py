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
    assert {"namespace.yaml", "pdb.yaml", "deployment.yaml", "networkpolicy.yaml"} <= resources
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
    assert "refusing PUBLIC" in deploy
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


def test_deploy_refuses_public_runtime_without_auth():
    env = dict(os.environ)
    for key in ("AUTH_TOKEN", "AUTH_TOKENS", "ALLOW_ANONYMOUS"):
        env.pop(key, None)
    env.update({"ACCOUNT_ID": "123456789012", "REGION": "eu-west-2",
                "IMAGE_URI": "123456789012.dkr.ecr.eu-west-2.amazonaws.com/pld:1"})
    proc = subprocess.run(["bash", str(ROOT / "deploy" / "agentcore" / "deploy.sh")],
                          env=env, capture_output=True, text=True)
    assert proc.returncode != 0
    assert "refusing PUBLIC" in proc.stderr
