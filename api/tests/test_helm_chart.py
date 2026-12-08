"""The Helm chart keeps the three containers apart: only the agent pod gets the agent connectors'
Secrets and the cluster read access; the api image has no agent-only parts and the agent image
no web server. Needs `helm` on PATH (skipped otherwise; CI installs it)."""

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CHART = ROOT / "deploy" / "helm" / "devops-portal"
AGENT_TYPES = {"kubernetes", "argocd", "jenkins", "prometheus", "loki", "elasticsearch",
               "cloudwatch", "aws", "nexus_iq", "bitbucket", "azure_devops"}  # fmt: skip

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not installed")

CONNECTORS = """
connectors:
  - name: llm
    type: llm
    config: { provider: litellm, base_url: http://llm }
    secretRef: { name: llm-gateway, keys: { api_key: token } }
  - name: jenkins
    type: jenkins
    config: { base_url: https://jenkins }
    secretRef: { name: jenkins-creds, keys: { user: user, api_token: token } }
  - name: bitbucket
    type: bitbucket
    config: { base_url: https://bitbucket }
    secretRef: { name: bitbucket-token, keys: { token: token } }
agent:
  kubernetes: { enabled: true, namespaces: [shop] }
"""


def render(tmp_path: Path, *sets: str) -> dict[tuple[str, str], dict]:
    values = tmp_path / "values.yaml"
    values.write_text(CONNECTORS, encoding="utf-8")
    args = ["helm", "template", "t", str(CHART), "-f", str(values)]
    for s in sets:
        args += ["--set", s]
    out = subprocess.run(args, capture_output=True, text=True, check=True).stdout
    docs = [d for d in yaml.safe_load_all(out) if d]
    return {(d["kind"], d["metadata"]["name"]): d for d in docs}


def secrets_of(deploy: dict) -> set[str]:
    return {v["secret"]["secretName"] for v in deploy["spec"]["template"]["spec"]["volumes"]
            if "secret" in v}  # fmt: skip


def test_agent_connector_secrets_and_cluster_access_are_only_in_the_agent_pod(tmp_path):
    objs = render(tmp_path)
    api = objs[("Deployment", "t-devops-portal-api")]
    agent = objs[("Deployment", "t-devops-portal-agent")]
    assert ("Deployment", "t-devops-portal-worker") not in objs  # jobs run inside the api
    assert secrets_of(api) == {"llm-gateway"}
    assert secrets_of(agent) == {
        "llm-gateway",
        "jenkins-creds",
        "bitbucket-token",
    }  # it calls the LLM
    assert api["spec"]["template"]["spec"]["automountServiceAccountToken"] is False
    assert agent["spec"]["template"]["spec"]["automountServiceAccountToken"] is True
    api_sa = api["spec"]["template"]["spec"]["serviceAccountName"]
    agent_sa = agent["spec"]["template"]["spec"]["serviceAccountName"]
    assert api_sa != agent_sa
    binding = objs[("RoleBinding", "t-devops-portal-agent-read")]
    assert [s["name"] for s in binding["subjects"]] == [agent_sa]
    images = [c["image"] for c in agent["spec"]["template"]["spec"]["containers"]]
    assert images[0].startswith("devops-portal-agent:")
    config = objs[("ConfigMap", "t-devops-portal")]["data"]
    assert config["PORTAL_BACKGROUND_JOBS"] == "inprocess"


def test_separate_background_jobs_and_network_policies(tmp_path):
    objs = render(tmp_path, "api.backgroundJobs.mode=separate", "networkPolicy.enabled=true")
    worker = objs[("Deployment", "t-devops-portal-worker")]
    assert secrets_of(worker) == {"llm-gateway"}
    assert objs[("ConfigMap", "t-devops-portal")]["data"]["PORTAL_BACKGROUND_JOBS"] == "separate"
    agent_policy = objs[("NetworkPolicy", "t-devops-portal-agent")]["spec"]
    assert agent_policy["ingress"] == [] and "Ingress" in agent_policy["policyTypes"]
    api_policy = objs[("NetworkPolicy", "t-devops-portal-api")]["spec"]
    sources = api_policy["ingress"][0]["from"]
    assert sources[0]["podSelector"]["matchLabels"]["app.kubernetes.io/component"] == "web"


def test_the_chart_and_the_code_agree_on_which_connectors_run_in_the_agent():
    from app.connectors.types import REGISTRY

    assert {t for t, k in REGISTRY.items() if k.runs_in == "agent"} == AGENT_TYPES
    helpers = (CHART / "templates" / "_helpers.tpl").read_text(encoding="utf-8")
    for t in AGENT_TYPES:
        assert f'"{t}"' in helpers


def test_the_agent_image_has_no_web_server_and_the_api_no_agent_only_dependency():
    """Dockerfile targets: `agent` syncs without the `server` group (uvicorn). There are no
    agent-only third-party packages: the agent's tools use httpx and boto3, which the api needs
    too (LLM gateway, SES, S3)."""
    text = (ROOT / "api" / "pyproject.toml").read_text(encoding="utf-8")
    deps = text.split("dependencies = [", 1)[1].split("]", 1)[0]
    assert "uvicorn" not in deps
    docker = (ROOT / "api" / "Dockerfile").read_text(encoding="utf-8")
    agent_stage = docker.split("AS agent", 1)[1].split("FROM ", 1)[0]
    assert "--no-default-groups --no-install-project" in agent_stage
    assert "--group server" not in agent_stage
    assert 'CMD ["python", "-m", "app.agent"]' in agent_stage
