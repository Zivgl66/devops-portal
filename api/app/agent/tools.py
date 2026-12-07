"""The agent's tools. Each declares whether it writes; everything in this slice only reads.

Tool output always goes through redact.clean() before the model or the run log sees it. Tools
for a connector type exist only when an enabled connector of that type is configured.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.infra import ServiceInfra
from app.agent.kubernetes import KubernetesClient, KubernetesError, as_text
from app.models import Comment, Service, Ticket
from app.services.assistant import Assistant
from app.services.tickets import ticket_key


class ToolError(Exception):
    """A tool refused or failed; the message goes back to the model as an error result."""


@dataclass
class Cluster:
    name: str
    client: KubernetesClient
    namespaces: set[str]  # what the agent may read in this cluster


@dataclass
class ToolContext:
    session: AsyncSession
    ticket: Ticket
    service: Service | None
    infra: ServiceInfra
    prefix: str
    assistant: Assistant | None = None
    clusters: dict[str, Cluster] = field(default_factory=dict)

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


Runner = Callable[[ToolContext, dict[str, Any]], Awaitable[str]]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    run: Runner
    connector_type: str | None = None  # None = portal data, always available
    writes: bool = False

    def definition(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
        }


def _schema(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": props,
        "required": required,
        "additionalProperties": False,
    }


CLUSTER = {"type": "string", "description": "Kubernetes connector name; omit for the service's"}
NAMESPACE = {"type": "string", "description": "Namespace"}


# --- portal tools -------------------------------------------------------------------------------


async def _service_info(ctx: ToolContext, _: dict[str, Any]) -> str:
    if ctx.service is None:
        return "This ticket has no service."
    return as_text({"service": ctx.service.name, "description": ctx.service.description,
                    "where_it_runs": ctx.infra.model_dump(exclude_none=True)})  # fmt: skip


async def _get_ticket(ctx: ToolContext, _: dict[str, Any]) -> str:
    t = ctx.ticket
    comments = await ctx.session.scalars(
        select(Comment).where(Comment.ticket_id == t.id).order_by(Comment.created_at).limit(20)
    )
    return as_text(
        {
            "key": ticket_key(ctx.prefix, t.number),
            "title": t.title,
            "type": t.ticket_type.name,
            "priority": t.priority,
            "status": t.status,
            "description": t.description,
            "fields": t.fields,
            "comments": [
                {"internal": c.internal, "text": c.body[:1500]} for c in comments.unique()
            ],
        }
    )


async def _similar_tickets(ctx: ToolContext, args: dict[str, Any]) -> str:
    if ctx.assistant is None:
        return "Memory search isn't available."
    hits = await ctx.assistant.search(
        ctx.session, str(args["query"]), include_private=True, limit=5
    )
    if not hits:
        return "No similar past fixes."
    return as_text(
        [
            {"title": h.entry.title, "cause": h.entry.cause, "fix": h.entry.fix, "score": h.score}
            for h in hits
        ]  # fmt: skip
    )


# --- kubernetes ---------------------------------------------------------------------------------


async def _k8s(call: Callable[[], Awaitable[Any]]) -> str:
    try:
        return as_text(await call())
    except KubernetesError as exc:
        raise ToolError(str(exc)) from exc


async def _list_pods(ctx: ToolContext, a: dict[str, Any]) -> str:
    c = ctx.cluster(a.get("cluster"))
    ns = ctx.namespace(c, a["namespace"])
    return await _k8s(lambda: c.client.list_pods(ns, a.get("label_selector")))


async def _pod_events(ctx: ToolContext, a: dict[str, Any]) -> str:
    c = ctx.cluster(a.get("cluster"))
    ns = ctx.namespace(c, a["namespace"])
    return await _k8s(lambda: c.client.pod_events(ns, a["pod"]))


async def _deployment(ctx: ToolContext, a: dict[str, Any]) -> str:
    c = ctx.cluster(a.get("cluster"))
    ns = ctx.namespace(c, a["namespace"])
    return await _k8s(lambda: c.client.deployment(ns, a["deployment"]))


async def _pod_logs(ctx: ToolContext, a: dict[str, Any]) -> str:
    c = ctx.cluster(a.get("cluster"))
    ns = ctx.namespace(c, a["namespace"])
    logs = await _k8s(
        lambda: c.client.pod_logs(ns, a["pod"], a.get("container"), bool(a.get("previous")))
    )
    return logs or "(no log output)"


TOOLS: list[Tool] = [
    Tool("service_info", "Where the ticket's service runs (cluster, namespace, deployment).",
         _schema({}, []), _service_info),
    Tool("get_ticket", "The ticket: title, description, form fields and comments.",
         _schema({}, []), _get_ticket),
    Tool("similar_tickets", "Past fixes from memory that look like this problem.",
         _schema({"query": {"type": "string"}}, ["query"]), _similar_tickets),
    Tool("k8s_list_pods", "Pods in a namespace with phase, restarts, container states and the "
         "last exit reason. Filter with a label selector.",
         _schema({"namespace": NAMESPACE, "label_selector": {"type": "string"}, "cluster": CLUSTER},
                 ["namespace"]), _list_pods, connector_type="kubernetes"),
    Tool("k8s_pod_events", "Recent events for one pod (scheduling, image pulls, OOM, probes).",
         _schema({"namespace": NAMESPACE, "pod": {"type": "string"}, "cluster": CLUSTER},
                 ["namespace", "pod"]), _pod_events, connector_type="kubernetes"),
    Tool("k8s_deployment_status", "A deployment's replicas, images, revision and conditions.",
         _schema({"namespace": NAMESPACE, "deployment": {"type": "string"}, "cluster": CLUSTER},
                 ["namespace", "deployment"]), _deployment, connector_type="kubernetes"),
    Tool("k8s_pod_logs", "The tail of a container's log; previous=true for the last crashed run.",
         _schema({"namespace": NAMESPACE, "pod": {"type": "string"},
                  "container": {"type": "string"}, "previous": {"type": "boolean"},
                  "cluster": CLUSTER}, ["namespace", "pod"]),
         _pod_logs, connector_type="kubernetes"),
]  # fmt: skip

BY_NAME = {t.name: t for t in TOOLS}


def available(connector_types: set[str]) -> list[Tool]:
    """Read-only tools whose connector is configured (writes come with a later slice)."""
    return [
        t
        for t in TOOLS
        if not t.writes and (t.connector_type is None or t.connector_type in connector_types)
    ]


def dumps_input(args: dict[str, Any]) -> str:
    return json.dumps(args, sort_keys=True)
