"""The agent's tools: portal data, Kubernetes, and every adapter in app/agent/adapters/.

Each tool declares whether it writes. Tool output always goes through redact.clean() before the
model or the run log sees it. Tools for a connector type exist only when an enabled connector of
that type is configured; write tools only exist as proposals (app/agent/actions.py).
"""

import json
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import select

from app.agent.adapters import ADAPTER_TOOLS
from app.agent.core import Cluster, Tool, ToolContext, ToolError, as_text
from app.agent.core import schema as _schema
from app.agent.kubernetes import KubernetesError
from app.models import Comment
from app.services.tickets import ticket_key

__all__ = ["BY_NAME", "TOOLS", "Cluster", "Tool", "ToolContext", "ToolError", "available"]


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
    previous = bool(a.get("previous"))
    try:
        logs = await _k8s(lambda: c.client.pod_logs(ns, a["pod"], a.get("container"), previous))
        gone = previous and (logs or "").startswith("unable to retrieve container logs")
    except ToolError:
        if not previous:
            raise
        gone = True
    if gone:
        # the kubelet already removed the crashed container; a crash-looping pod's current run
        # usually prints the same lines
        logs = await _k8s(lambda: c.client.pod_logs(ns, a["pod"], a.get("container"), False))
        return "(the previous run's log is gone; this is the current run)\n" + (logs or "")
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
TOOLS += ADAPTER_TOOLS

BY_NAME = {t.name: t for t in TOOLS}


def available(connector_types: set[str], writable: set[str] | None = None) -> list[Tool]:
    """Tools whose connector is configured; write tools only for types that have a connector
    with allow_writes on (they propose changes; see app/agent/actions.py)."""
    writable = writable or set()
    return [
        t
        for t in TOOLS
        if (t.connector_type is None or t.connector_type in connector_types)
        and (not t.writes or t.connector_type in writable)
    ]


def dumps_input(args: dict[str, Any]) -> str:
    return json.dumps(args, sort_keys=True)
