"""Random secrets for the local stacks, so none live in the repo.

    python -m scripts.dev_secrets compose /run/portal   # files for docker compose (idempotent)
    python -m scripts.dev_secrets k8s <secret name>     # a Secret manifest for kind, on stdout

compose writes (only what's missing, so values survive restarts):
    settings/portal_<setting>          read by the api and agent through PORTAL_SETTINGS_DIR
    api-secrets/<secret>/<key>         connector secrets the api may read
    agent-secrets/<secret>/<key>       connector secrets the agent reads (incl. the agent-only ones)

The fake servers accept any token, so random ones work. Production never uses this script: its
secrets come from your own Kubernetes Secrets (see the Helm chart's README).
"""

import base64
import json
import os
import secrets
import sys
from pathlib import Path


def _token() -> str:
    return secrets.token_urlsafe(32)


def _fernet_key() -> str:
    return base64.urlsafe_b64encode(os.urandom(32)).decode()


def _values() -> dict[str, dict[str, str]]:
    llm_key = _token()
    return {
        # the portal's own settings
        "settings": {
            "portal_dev_auth_secret": _token(),
            "portal_connectors_encryption_key": _fernet_key(),
            "portal_jira_token": _token(),
        },
        "api-secrets": {"llm-gateway/api-key": llm_key},
        "agent-secrets": {
            "llm-gateway/api-key": llm_key,
            "fake-k8s/token": _token(),
            "fake-ops/token": _token(),
            "fake-ops/user": "portal-agent",
        },
    }


def compose(root: Path) -> None:
    for folder, files in _values().items():
        for name, value in files.items():
            path = root / folder / name
            if path.exists():
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value, encoding="utf-8")
            print(f"created {folder}/{name}")
    # readable by the portal's non-root user; this is a local dev stack only
    for path in root.rglob("*"):
        path.chmod(0o755 if path.is_dir() else 0o644)


K8S = {
    "devops-portal": lambda: {
        "PORTAL_DEV_AUTH_SECRET": _token(),
        "PORTAL_JIRA_TOKEN": _token(),
        "PORTAL_CONNECTORS_ENCRYPTION_KEY": _fernet_key(),
    },
    "llm-gateway": lambda: {"api-key": _token()},
    "fake-ops": lambda: {"token": _token(), "user": "portal-agent"},
    "postgres": lambda: {
        "POSTGRES_USER": "portal",
        "POSTGRES_PASSWORD": _token(),
        "POSTGRES_DB": "devops_portal",
    },
}


def k8s(name: str) -> None:
    manifest = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": name},
        "type": "Opaque",
        "stringData": K8S[name](),
    }
    print(json.dumps(manifest))


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["compose", root]:
            compose(Path(root))
        case ["k8s", name] if name in K8S:
            k8s(name)
        case _:
            sys.exit(__doc__)
