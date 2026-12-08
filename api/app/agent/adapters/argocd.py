"""Argo CD, read-only: an application's sync and health, the last sync result, recent history."""

from fnmatch import fnmatch
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.agent.core import (
    BUILDERS,
    HttpSource,
    SourceError,
    Tool,
    ToolContext,
    ToolError,
    as_text,
    connector_arg,
    schema,
)
from app.connectors.types import CheckResult, ConnectorType


class ArgoCdConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str = Field(description="Argo CD server URL, e.g. https://argocd.example")
    verify_tls: bool = Field(True, description="Verify the server's certificate")
    apps: list[str] = Field(
        default_factory=lambda: ["*"], description="Applications the agent may read (globs)"
    )


def build(config: ArgoCdConfig, secrets: dict[str, str], transport: Any = None) -> HttpSource:
    token = secrets.get("token", "")
    return HttpSource(
        config.base_url,
        name="Argo CD",
        headers={"Authorization": f"Bearer {token}"} if token else {},
        verify=config.verify_tls,
        transport=transport,
    )


def summarize(app: dict[str, Any]) -> dict[str, Any]:
    status = app.get("status", {})
    op = status.get("operationState") or {}
    sync_result = op.get("syncResult") or {}
    resources = status.get("resources", []) or []
    return {
        "name": app.get("metadata", {}).get("name"),
        "project": app.get("spec", {}).get("project"),
        "repo": (app.get("spec", {}).get("source") or {}).get("repoURL"),
        "target_revision": (app.get("spec", {}).get("source") or {}).get("targetRevision"),
        "sync": (status.get("sync") or {}).get("status"),
        "synced_revision": (status.get("sync") or {}).get("revision"),
        "health": (status.get("health") or {}).get("status"),
        "health_message": (status.get("health") or {}).get("message"),
        "conditions": [
            {"type": c.get("type"), "message": c.get("message")}
            for c in status.get("conditions", []) or []
        ],
        "last_operation": {
            "phase": op.get("phase"),
            "message": op.get("message"),
            "started": op.get("startedAt"),
            "finished": op.get("finishedAt"),
            "failed_resources": [
                {k: r.get(k) for k in ("kind", "name", "namespace", "status", "message")}
                for r in sync_result.get("resources", []) or []
                if r.get("status") not in (None, "Synced")
            ],
        }
        if op
        else None,
        "unhealthy_resources": [
            {
                "kind": r.get("kind"),
                "name": r.get("name"),
                "namespace": r.get("namespace"),
                "health": (r.get("health") or {}).get("status"),
                "message": (r.get("health") or {}).get("message"),
            }
            for r in resources
            if (r.get("health") or {}).get("status") not in (None, "Healthy")
            or r.get("status") == "OutOfSync"
        ][:20],
        "history": [
            {"revision": h.get("revision"), "deployed_at": h.get("deployedAt")}
            for h in (status.get("history") or [])[-3:]
        ],
    }


async def app_status(ctx: ToolContext, a: dict[str, Any]) -> str:
    client, config = ctx.client("argocd", a.get("connector"))
    mapped = ctx.mapping("argocd")
    name = a.get("app") or (mapped.app if mapped else "")
    if not name:
        raise ToolError("which application? the service has no Argo CD mapping")
    if not any(fnmatch(name, p) for p in config.apps):
        raise ToolError(f"application {name!r} is not in this connector's allowlist")
    return as_text(summarize(await client.get(f"/api/v1/applications/{name}")))


async def test(_: Any, config: BaseModel, secrets: dict[str, str]) -> CheckResult:
    assert isinstance(config, ArgoCdConfig)
    client = BUILDERS["argocd"](config, secrets, None)
    try:
        version = await client.get("/api/version")
        apps = await client.get("/api/v1/applications", {"fields": "items.metadata.name"})
        count = len((apps or {}).get("items") or [])
        return CheckResult(True, f"Argo CD {version.get('Version', '?')}; {count} applications")
    except SourceError as exc:
        return CheckResult(False, str(exc))
    finally:
        await client.aclose()


BUILDERS["argocd"] = build

TYPE = ConnectorType(
    runs_in="agent",
    name="argocd",
    label="Argo CD",
    description="Application sync and health, the last sync result and recent history, for "
    "the diagnosis agent. A read-only token (role with applications, get).",
    config_model=ArgoCdConfig,
    secret_fields=("token",),
    writes=False,
    test=test,
)

TOOLS = [
    Tool(
        "argocd_app_status",
        "An Argo CD application's sync status, health, conditions, the last sync operation "
        "(with failed resources), unhealthy resources and the last deployed revisions.",
        schema({"app": {"type": "string", "description": "Application; omit for the service's"},
                "connector": connector_arg("Argo CD")}, []),
        app_status,
        connector_type="argocd",
        label="Checked the Argo CD app",
    ),
]  # fmt: skip
