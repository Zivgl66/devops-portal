"""Prometheus (or a compatible API: Thanos, Mimir, VictoriaMetrics), read-only: instant and
range queries with caps on range, step and series, and the alerts that are firing."""

import re
import time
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
    clamp,
    connector_arg,
    schema,
)
from app.connectors.types import CheckResult, ConnectorType

MAX_SERIES = 30
MAX_POINTS = 240
MATCHER = re.compile(r'(\w+)\s*=\s*"([^"]*)"')


class PrometheusConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str = Field(description="Prometheus URL, e.g. https://prometheus.example")
    verify_tls: bool = Field(True, description="Verify the server's certificate")
    username: str = Field("", description="Basic auth user; empty = the token is a Bearer token")
    org_id: str = Field("", description="X-Scope-OrgID for Mimir/Cortex/Thanos tenants")
    max_range_hours: int = Field(24, ge=1, le=168, description="Longest range query allowed")


def auth_parts(username: str, token: str, org_id: str = "") -> tuple[dict[str, str], Any]:
    """Headers and httpx auth for "Bearer token" or "Basic username:token" (+ tenant header)."""
    headers = {"X-Scope-OrgID": org_id} if org_id else {}
    if username:
        return headers, (username, token)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers, None


def build(config: PrometheusConfig, secrets: dict[str, str], transport: Any = None) -> HttpSource:
    headers, basic = auth_parts(config.username, secrets.get("token", ""), config.org_id)
    return HttpSource(config.base_url, name="Prometheus", headers=headers, auth=basic,
                      verify=config.verify_tls, transport=transport)  # fmt: skip


def with_selector(ctx: ToolContext, query: str) -> str:
    """Replace {{selector}} with the service's label matchers."""
    query = (query or "").strip()
    if not query:
        raise ToolError("query is required")
    if "{{selector}}" in query:
        mapped = ctx.mapping("prometheus")
        if not mapped or not mapped.selector:
            raise ToolError("the service has no Prometheus selector; write the labels out")
        query = query.replace("{{selector}}", mapped.selector)
    return query


def _num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _data(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict) or body.get("status") != "success":
        raise ToolError(f"Prometheus: {(body or {}).get('error', 'unexpected answer')}")
    return body.get("data") or {}


async def query(ctx: ToolContext, a: dict[str, Any]) -> str:
    client, _ = ctx.client("prometheus", a.get("connector"))
    q = with_selector(ctx, a.get("query", ""))
    data = _data(await client.get("/api/v1/query", {"query": q}))
    result = data.get("result")
    if data.get("resultType") in ("scalar", "string"):
        return as_text({"query": q, "value": result[1] if result else None})
    series = [{"labels": r.get("metric", {}), "value": (r.get("value") or [None, None])[1]}
              for r in result or []]  # fmt: skip
    out: dict[str, Any] = {"query": q, "series": len(series), "result": series[:MAX_SERIES]}
    if len(series) > MAX_SERIES:
        out["note"] = f"first {MAX_SERIES} of {len(series)} series; aggregate to see all"
    return as_text(out)


async def query_range(ctx: ToolContext, a: dict[str, Any]) -> str:
    client, config = ctx.client("prometheus", a.get("connector"))
    q = with_selector(ctx, a.get("query", ""))
    minutes = clamp(a.get("minutes"), 5, config.max_range_hours * 60, 60)
    end = time.time()
    start = end - minutes * 60
    step = max(clamp(a.get("step_seconds"), 15, 3600, 60), int(minutes * 60 / MAX_POINTS) + 1)
    data = _data(await client.get("/api/v1/query_range",
                                  {"query": q, "start": start, "end": end,
                                   "step": step}))  # fmt: skip
    series = []
    for r in data.get("result") or []:
        points = [(t, _num(v)) for t, v in r.get("values") or []]
        values = [v for _, v in points if v is not None]
        if not values:
            continue
        stride = max(1, len(points) // 12)
        series.append({
            "labels": r.get("metric", {}),
            "min": min(values), "max": max(values), "first": values[0], "last": values[-1],
            "points": len(points),
            "samples": [[time.strftime("%H:%M", time.gmtime(t)), v]
                        for t, v in points[::stride]][:13],
        })  # fmt: skip
    out: dict[str, Any] = {"query": q, "minutes": minutes, "step_seconds": step,
                           "series": len(series), "result": series[:MAX_SERIES]}  # fmt: skip
    if len(series) > MAX_SERIES:
        out["note"] = f"first {MAX_SERIES} of {len(series)} series; aggregate to see all"
    return as_text(out)


def _matches(labels: dict[str, str], selector: str) -> bool:
    wanted = MATCHER.findall(selector or "")
    return bool(wanted) and all(labels.get(k) == v for k, v in wanted)


async def alerts(ctx: ToolContext, a: dict[str, Any]) -> str:
    client, _ = ctx.client("prometheus", a.get("connector"))
    mapped = ctx.mapping("prometheus")
    selector = mapped.selector if mapped else ""
    found = []
    for al in _data(await client.get("/api/v1/alerts")).get("alerts") or []:
        labels = al.get("labels") or {}
        found.append({
            "alertname": labels.get("alertname"),
            "state": al.get("state"),
            "since": al.get("activeAt"),
            "severity": labels.get("severity"),
            "labels": {k: v for k, v in labels.items() if k not in ("alertname", "severity")},
            "summary": (al.get("annotations") or {}).get("summary")
            or (al.get("annotations") or {}).get("description"),
            "matches_service": _matches(labels, selector),
        })  # fmt: skip
    found.sort(key=lambda x: (not x["matches_service"], x["state"] != "firing"))
    return as_text({"service_selector": selector or None, "alerts": len(found),
                    "result": found[:MAX_SERIES]})  # fmt: skip


async def test(_: Any, config: BaseModel, secrets: dict[str, str]) -> CheckResult:
    assert isinstance(config, PrometheusConfig)
    client = BUILDERS["prometheus"](config, secrets, None)
    try:
        info = await client.get("/api/v1/status/buildinfo", ok_404=True)
        up = _data(await client.get("/api/v1/query", {"query": "count(up)"})).get("result") or []
        targets = up[0]["value"][1] if up else "0"
        version = ((info or {}).get("data") or {}).get("version", "?")
        return CheckResult(True, f"Prometheus {version}; {targets} targets")
    except (SourceError, ToolError) as exc:
        return CheckResult(False, str(exc))
    finally:
        await client.aclose()


BUILDERS["prometheus"] = build

TYPE = ConnectorType(
    runs_in="agent",
    name="prometheus",
    label="Prometheus",
    description="PromQL instant and range queries (capped) and firing alerts for the diagnosis "
    "agent. Also Thanos, Mimir and VictoriaMetrics (set org_id for a tenant).",
    config_model=PrometheusConfig,
    secret_fields=("token",),
    writes=False,
    test=test,
)

_Q = {"type": "string",
      "description": "PromQL; {{selector}} = the service's label matchers"}  # fmt: skip

TOOLS = [
    Tool(
        "prometheus_query",
        "Run a PromQL instant query (current values). Up to 30 series are returned.",
        schema({"query": _Q, "connector": connector_arg("Prometheus")}, ["query"]),
        query,
        connector_type="prometheus",
        label="Queried Prometheus",
    ),
    Tool(
        "prometheus_query_range",
        "Run a PromQL range query over the last N minutes; each series comes back summarized "
        "(min, max, first, last, ~12 samples), up to 30 series.",
        schema({"query": _Q,
                "minutes": {"type": "integer", "description": "Window, default 60"},
                "step_seconds": {"type": "integer", "description": "Resolution, default 60"},
                "connector": connector_arg("Prometheus")}, ["query"]),
        query_range,
        connector_type="prometheus",
        label="Queried a Prometheus range",
    ),
    Tool(
        "prometheus_alerts",
        "Alerts that are firing or pending, the service's own (by its label matchers) first.",
        schema({"connector": connector_arg("Prometheus")}, []),
        alerts,
        connector_type="prometheus",
        label="Checked firing alerts",
    ),
]  # fmt: skip
