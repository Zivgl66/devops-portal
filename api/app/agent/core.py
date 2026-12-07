"""What every agent adapter shares: tool definitions, the HTTP client, connector selection.

Kept free of heavy imports (models, services) so that connector types can be declared next to
their adapter (app/agent/adapters/) and registered from app/connectors/types.py.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:  # pragma: no cover
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.agent.infra import ServiceInfra
    from app.agent.kubernetes import KubernetesClient
    from app.connectors.store import Resolved
    from app.models import Service, Ticket
    from app.services.assistant import Assistant


class ToolError(Exception):
    """A tool refused or failed; the message goes back to the model as an error result."""


class SourceError(ToolError):
    """An external system answered with an error or couldn't be reached."""


def as_text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, indent=1, default=str)


def schema(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": props,
        "required": required,
        "additionalProperties": False,
    }


def connector_arg(kind: str) -> dict[str, str]:
    return {"type": "string", "description": f"{kind} connector name; omit for the service's"}


class HttpSource:
    """A small JSON/text client for one external system (GET-heavy, errors as SourceError)."""

    def __init__(
        self,
        base_url: str,
        *,
        name: str,
        headers: dict[str, str] | None = None,
        auth: httpx.Auth | tuple[str, str] | None = None,
        verify: bool | str = True,
        timeout: float = 20,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.http = httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers or {},
            auth=auth,
            verify=verify,
            timeout=timeout,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self.http.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        data: Any = None,
        files: Any = None,
        headers: dict[str, str] | None = None,
        text: bool = False,
        ok_404: bool = False,
        response: bool = False,
    ) -> Any:
        clean = {k: v for k, v in (params or {}).items() if v not in (None, "")}
        try:
            resp = await self.http.request(method, path, params=clean, json=json, data=data,
                                           files=files, headers=headers)  # fmt: skip
        except httpx.HTTPError as exc:
            raise SourceError(f"{self.name}: cannot reach {self.base_url}: {exc}") from exc
        if resp.status_code == 404 and ok_404:
            return None
        if resp.status_code in (401, 403):
            raise SourceError(
                f"{self.name}: not allowed ({resp.status_code}); check its credentials"
            )
        if resp.status_code == 404:
            raise SourceError(f"{self.name}: not found ({path})")
        if resp.status_code >= 400:
            raise SourceError(f"{self.name}: error {resp.status_code}: {resp.text[:300]}")
        if response:
            return resp
        if text:
            return resp.text
        if not resp.content:
            return None
        try:
            return resp.json()
        except ValueError as exc:
            raise SourceError(f"{self.name}: expected JSON, got {resp.text[:200]!r}") from exc

    async def get(self, path: str, params: dict[str, Any] | None = None, **kw: Any) -> Any:
        return await self.request("GET", path, params=params, **kw)

    async def post(self, path: str, json: Any = None, **kw: Any) -> Any:
        return await self.request("POST", path, json=json, **kw)

    def path_of(self, url: str) -> str:
        """A URL the system returned (absolute or relative), as a path under base_url."""
        if url.startswith(self.base_url):
            return url[len(self.base_url) :] or "/"
        if "://" in url:
            raise SourceError(f"{self.name}: unexpected URL {url}")
        return url if url.startswith("/") else "/" + url


@dataclass
class Cluster:
    name: str
    client: "KubernetesClient"
    namespaces: set[str]  # what the agent may read in this cluster


Builder = Callable[[Any, dict[str, str], Any], Any]  # (config, secrets, transport) -> client
BUILDERS: dict[str, Builder] = {}


@dataclass
class ToolContext:
    session: "AsyncSession"
    ticket: "Ticket"
    service: "Service | None"
    infra: "ServiceInfra"
    prefix: str
    assistant: "Assistant | None" = None
    clusters: dict[str, Cluster] = field(default_factory=dict)
    # enabled connectors by type, and test transports by type (None in production)
    connectors: dict[str, list["Resolved"]] = field(default_factory=dict)
    transports: dict[str, Any] = field(default_factory=dict)
    run_id: Any = None
    settings: Any = None  # app.config.Settings (write actions read their caps from it)
    _clients: dict[str, Any] = field(default_factory=dict)

    # --- kubernetes (clusters are built up front: the namespace allowlist depends on them)
    def cluster(self, name: str | None) -> Cluster:
        if not self.clusters:
            raise ToolError("no Kubernetes connector is configured")
        if name:
            if name not in self.clusters:
                raise ToolError(f"unknown cluster {name!r}; known: {', '.join(self.clusters)}")
            return self.clusters[name]
        mapped = self.infra.kubernetes.connector if self.infra.kubernetes else ""
        if mapped and mapped in self.clusters:
            return self.clusters[mapped]
        if "kubernetes" in self.clusters:
            return self.clusters["kubernetes"]
        return next(iter(self.clusters.values()))

    def namespace(self, cluster: Cluster, namespace: str) -> str:
        if namespace not in cluster.namespaces:
            allowed = ", ".join(sorted(cluster.namespaces)) or "none"
            raise ToolError(f"namespace {namespace!r} is not readable here (allowed: {allowed})")
        return namespace

    # --- every other connector type
    def mapping(self, kind: str) -> Any:
        """The service's infra section for this connector type (or None)."""
        return getattr(self.infra, kind, None)

    def resolved(self, kind: str, name: str | None = None) -> "Resolved":
        options = self.connectors.get(kind) or []
        if not options:
            raise ToolError(f"no {kind} connector is configured")
        wanted = name or getattr(self.mapping(kind), "connector", "") or ""
        if wanted:
            for c in options:
                if c.name == wanted:
                    return c
            known = ", ".join(c.name for c in options)
            raise ToolError(f"unknown {kind} connector {wanted!r}; known: {known}")
        return next((c for c in options if c.name == kind), options[0])

    def client(self, kind: str, name: str | None = None) -> tuple[Any, Any]:
        """(client, config) for a connector, built once per run."""
        c = self.resolved(kind, name)
        if c.name not in self._clients:
            self._clients[c.name] = BUILDERS[kind](c.config, c.secrets, self.transports.get(kind))
        return self._clients[c.name], c.config

    async def aclose(self) -> None:
        for client in self._clients.values():
            close = getattr(client, "aclose", None)
            if close is not None:
                await close()
        self._clients.clear()
        for cl in self.clusters.values():
            await cl.client.aclose()


Runner = Callable[[ToolContext, dict[str, Any]], Awaitable[str]]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    run: Runner
    connector_type: str | None = None  # None = portal data, always available
    writes: bool = False
    label: str = ""  # how the run log names it ("Listed pods")

    def definition(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
        }


def clamp(value: Any, low: int, high: int, default: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, n))


def tail_lines(text: str, lines: int) -> str:
    parts = text.splitlines()
    cut = len(parts) - lines
    body = "\n".join(parts[-lines:])
    return f"[{cut} earlier lines not shown]\n{body}" if cut > 0 else body
