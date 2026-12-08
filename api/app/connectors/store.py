"""Where connectors come from, and the merged view the app runs on.

Three sources, highest priority first:

1. **Git**: YAML documents in PORTAL_CONNECTORS_PATH (a file or a directory of *.yaml), rendered
   by the Helm chart from `values.yaml -> connectors` into a ConfigMap. Read-only in the UI.
   Secrets come from `spec.secretRef`: the environment variable PORTAL_SECRET_<SECRET_NAME>_<KEY>
   (upper case, "-" and "." become "_") if set, else a Kubernetes Secret mounted at
   PORTAL_CONNECTORS_SECRETS_DIR/<secret name>/<key>.
2. **UI**: rows in the `connectors` table, created by admins. Secrets are encrypted with
   PORTAL_CONNECTORS_ENCRYPTION_KEY (Fernet) and never returned by the API.
3. **env** (deprecated): the old PORTAL_LLM_* variables, as an implicit connector named "llm"
   when no other llm connector exists.

A name defined in Git hides a UI connector with the same name.

The documents look like a Kubernetes object, so they can become a real CRD later:

    apiVersion: portal.devops/v1alpha1
    kind: Connector
    metadata: {name: llm}
    spec:
      type: llm
      enabled: true
      config: {provider: litellm, base_url: "https://litellm.example.internal", ...}
      secretRef: {name: llm-gateway, keys: {api_key: token}}

String values in Git documents may use ${VAR} or ${VAR:-default} to read the environment.
"""

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import yaml
from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.connectors.types import REGISTRY, LlmConfig
from app.models import Connector

API_VERSION = "portal.devops/v1alpha1"
NAME_PATTERN = r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$"
Source = Literal["git", "ui", "env"]


class ConnectorError(Exception):
    pass


class SecretRef(BaseModel):
    name: str
    keys: dict[str, str] = Field(default_factory=dict)  # secret field -> key in the Secret


class Metadata(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)


class Spec(BaseModel):
    type: str
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)
    secretRef: SecretRef | None = None  # noqa: N815 - Kubernetes field name


class ConnectorDoc(BaseModel):
    apiVersion: str = API_VERSION  # noqa: N815
    kind: Literal["Connector"] = "Connector"
    metadata: Metadata
    spec: Spec


class Empty(BaseModel):
    """The config of a connector that couldn't be loaded."""


@dataclass
class Resolved:
    """A connector as the app uses it: validated config plus its secrets."""

    name: str
    type: str
    source: Source
    enabled: bool
    config: BaseModel
    secrets: dict[str, str] = field(default_factory=dict)
    error: str | None = None  # set when it couldn't be loaded; such connectors aren't used
    # secret fields a Git connector's secretRef names. Agent connectors' Secrets are mounted in
    # the agent pod only, so the api counts a named one as set without reading it.
    declared: frozenset[str] = frozenset()

    def secret_state(self) -> dict[str, bool]:
        kind = REGISTRY.get(self.type)
        if kind is None:
            return {}
        held_by_agent = kind.runs_in == "agent"
        return {
            f: bool(self.secrets.get(f)) or (held_by_agent and f in self.declared)
            for f in kind.secret_fields
        }


def validate_config(type_name: str, config: dict[str, Any]) -> BaseModel:
    kind = REGISTRY.get(type_name)
    if kind is None:
        raise ConnectorError(f"unknown connector type {type_name!r}")
    try:
        return kind.config_model.model_validate(config)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'config'}: {e['msg']}" for e in exc.errors()
        )
        raise ConnectorError(problems) from exc


# --- Git ---------------------------------------------------------------------------------------

_VAR = re.compile(r"\$\{([A-Z0-9_]+)(?::-([^}]*))?\}")


def _interpolate(value: Any) -> Any:
    if isinstance(value, str):
        return _VAR.sub(lambda m: os.environ.get(m.group(1)) or (m.group(2) or ""), value)
    if isinstance(value, dict):
        return {k: _interpolate(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_interpolate(v) for v in value]
    return value


def _files(path: str) -> list[Path]:
    if not path:
        return []
    p = Path(path)
    if p.is_dir():
        return sorted(f for f in p.iterdir() if f.suffix in (".yaml", ".yml") and f.is_file())
    return [p] if p.is_file() else []


def git_fingerprint(settings: Settings) -> str:
    h = hashlib.sha256()
    for f in _files(settings.connectors_path):
        h.update(f.read_bytes())
    return h.hexdigest()


def _env_name(secret: str, key: str) -> str:
    return "PORTAL_SECRET_" + re.sub(r"[^A-Z0-9]", "_", f"{secret}_{key}".upper())


def read_secret_ref(settings: Settings, ref: SecretRef) -> dict[str, str]:
    out = {}
    for field_name, key in ref.keys.items():
        # an env var (set on purpose, e.g. a real key in .env) wins over a mounted file
        file = Path(settings.connectors_secrets_dir) / ref.name / key
        if value := os.environ.get(_env_name(ref.name, key)):
            out[field_name] = value
        elif file.is_file():
            out[field_name] = file.read_text(encoding="utf-8").strip()
    return out


def load_git(settings: Settings) -> list[Resolved]:
    """Every connector document under PORTAL_CONNECTORS_PATH; broken ones carry an error."""
    out: list[Resolved] = []
    for file in _files(settings.connectors_path):
        for raw in yaml.safe_load_all(file.read_text(encoding="utf-8")):
            docs = raw if isinstance(raw, list) else [raw]
            for item in docs:
                if not item:
                    continue
                name = str((item.get("metadata") or {}).get("name", "?"))
                try:
                    doc = ConnectorDoc.model_validate(_interpolate(item))
                    if doc.apiVersion != API_VERSION:
                        raise ConnectorError(f"apiVersion must be {API_VERSION}")
                    config = validate_config(doc.spec.type, doc.spec.config)
                    secrets = (
                        read_secret_ref(settings, doc.spec.secretRef) if doc.spec.secretRef else {}
                    )
                    declared = frozenset(doc.spec.secretRef.keys) if doc.spec.secretRef else ()
                    out.append(Resolved(doc.metadata.name, doc.spec.type, "git",
                                        doc.spec.enabled, config, secrets,
                                        declared=frozenset(declared)))  # fmt: skip
                except (ValidationError, ConnectorError) as exc:
                    out.append(_broken(name, str((item.get("spec") or {}).get("type", "?")), exc))
    return out


def _broken(name: str, type_name: str, exc: Exception) -> Resolved:
    return Resolved(name, type_name, "git", False, Empty(), error=file_error(exc))


def file_error(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())
    return str(exc)


# --- UI (database) -----------------------------------------------------------------------------


def _fernet(settings: Settings) -> Fernet | None:
    key = settings.connectors_encryption_key.get_secret_value()
    return Fernet(key.encode()) if key else None


def encrypt_secrets(settings: Settings, secrets: dict[str, str]) -> str | None:
    if not secrets:
        return None
    fernet = _fernet(settings)
    if fernet is None:
        raise ConnectorError(
            "set PORTAL_CONNECTORS_ENCRYPTION_KEY (a Fernet key) to store secrets from the UI"
        )
    return fernet.encrypt(json.dumps(secrets).encode()).decode()


def decrypt_secrets(settings: Settings, token: str | None) -> dict[str, str]:
    if not token:
        return {}
    fernet = _fernet(settings)
    if fernet is None:
        raise ConnectorError("PORTAL_CONNECTORS_ENCRYPTION_KEY is not set")
    try:
        return json.loads(fernet.decrypt(token.encode()))
    except InvalidToken as exc:
        raise ConnectorError("can't decrypt the secrets (was the key changed?)") from exc


def from_row(settings: Settings, row: Connector) -> Resolved:
    try:
        config = validate_config(row.type, row.config)
        secrets = decrypt_secrets(settings, row.secrets_encrypted)
        return Resolved(row.name, row.type, "ui", row.enabled, config, secrets)
    except ConnectorError as exc:
        return Resolved(row.name, row.type, "ui", False, Empty(), error=str(exc))


async def db_fingerprint(session: AsyncSession) -> str:
    count, latest = (
        await session.execute(select(func.count(), func.max(Connector.updated_at)))
    ).one()
    return f"{count}:{latest.isoformat() if isinstance(latest, datetime) else ''}"


# --- merged view -------------------------------------------------------------------------------


def from_env(settings: Settings) -> Resolved | None:
    """The deprecated PORTAL_LLM_* settings as an implicit connector."""
    if settings.llm_provider == "litellm" and not settings.llm_base_url:
        return None
    config = LlmConfig(
        provider=settings.llm_provider,
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        chat_model=settings.llm_chat_model,
        fallback_model=settings.llm_fallback_model,
        effort=settings.llm_effort,  # type: ignore[arg-type]
        embedding_model=settings.llm_embedding_model,
        aws_region=settings.aws_region,
    )
    secrets = {"api_key": settings.llm_api_key.get_secret_value()}
    return Resolved("llm", "llm", "env", True, config, {k: v for k, v in secrets.items() if v})


async def load_all(session: AsyncSession, settings: Settings) -> list[Resolved]:
    git = load_git(settings)
    names = {c.name for c in git}
    rows = (await session.scalars(select(Connector).order_by(Connector.name))).all()
    ui = [from_row(settings, r) for r in rows if r.name not in names]
    merged = sorted(git + ui, key=lambda c: c.name)
    if not any(c.type == "llm" for c in merged) and (env := from_env(settings)) is not None:
        merged.append(env)
    return merged


def pick(connectors: list[Resolved], type_name: str) -> Resolved | None:
    """The connector the app uses for a type: enabled and loadable, the one named after the type
    if there is one, else the first by name."""
    usable = [c for c in connectors if c.type == type_name and c.enabled and c.error is None]
    named = [c for c in usable if c.name == type_name]
    return (named or usable or [None])[0]
