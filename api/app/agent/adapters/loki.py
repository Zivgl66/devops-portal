"""Grafana Loki, read-only: LogQL over a capped time window and line count."""

import time
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.agent.adapters.prometheus import auth_parts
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

PIPELINE_START = ("|", "!=", "!~")
LINE_CHARS = 500


class LokiConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str = Field(description="Loki URL, e.g. https://loki.example")
    verify_tls: bool = Field(True, description="Verify the server's certificate")
    username: str = Field("", description="Basic auth user; empty = the token is a Bearer token")
    tenant: str = Field("", description="X-Scope-OrgID (multi-tenant Loki)")
    max_minutes: int = Field(360, ge=5, le=1440, description="Longest window a query may cover")


def build(config: LokiConfig, secrets: dict[str, str], transport: Any = None) -> HttpSource:
    headers, basic = auth_parts(config.username, secrets.get("token", ""), config.tenant)
    return HttpSource(config.base_url, name="Loki", headers=headers, auth=basic,
                      verify=config.verify_tls, transport=transport)  # fmt: skip


def full_query(ctx: ToolContext, query: str) -> str:
    """A bare pipeline (|= "ERROR") is appended to the service's stream selector."""
    query = (query or "").strip()
    if query.startswith(PIPELINE_START) or not query:
        mapped = ctx.mapping("loki")
        if not mapped:
            raise ToolError("the service has no Loki selector; start the query with {labels}")
        return f"{mapped.selector} {query}".strip()
    if not query.startswith("{") and "{" not in query:
        raise ToolError('a LogQL query needs a stream selector, e.g. {namespace="shop"} |= "x"')
    return query


def _short(labels: dict[str, str]) -> str:
    keep = ("namespace", "app", "pod", "container", "service_name", "job", "level")
    return ",".join(f"{k}={labels[k]}" for k in keep if k in labels)


async def query(ctx: ToolContext, a: dict[str, Any]) -> str:
    client, config = ctx.client("loki", a.get("connector"))
    q = full_query(ctx, a.get("query", ""))
    minutes = clamp(a.get("minutes"), 1, config.max_minutes, 60)
    limit = clamp(a.get("limit"), 1, 200, 100)
    end = time.time_ns()
    params = {"query": q, "start": end - minutes * 60 * 10**9, "end": end, "limit": limit,
              "direction": "backward"}  # fmt: skip
    body = await client.get("/loki/api/v1/query_range", params)
    data = (body or {}).get("data") or {}
    if data.get("resultType") == "matrix":  # a metric query (count_over_time, rate...)
        series = [
            {"labels": r.get("metric", {}), "last": (r.get("values") or [[None, None]])[-1][1],
             "max": max((float(v) for _, v in r.get("values") or []), default=None)}
            for r in data.get("result") or []
        ]  # fmt: skip
        return as_text({"query": q, "minutes": minutes, "series": series[:30]})
    lines = []
    for stream in data.get("result") or []:
        tag = _short(stream.get("stream") or {})
        for ts, line in stream.get("values") or []:
            lines.append((int(ts), tag, line[:LINE_CHARS]))
    lines.sort(reverse=True)
    lines = lines[:limit]
    head = f"{q} over {minutes} min: {len(lines)} lines (newest first)"
    if not lines:
        return head
    body_lines = [
        f"{datetime.fromtimestamp(ts / 1e9, UTC).strftime('%H:%M:%S')} [{tag}] {line}"
        for ts, tag, line in lines
    ]
    return head + "\n" + "\n".join(body_lines)


async def test(_: Any, config: BaseModel, secrets: dict[str, str]) -> CheckResult:
    assert isinstance(config, LokiConfig)
    client = BUILDERS["loki"](config, secrets, None)
    try:
        labels = (await client.get("/loki/api/v1/labels") or {}).get("data") or []
        return CheckResult(True, f"Loki: {len(labels)} labels ({', '.join(labels[:5])})")
    except SourceError as exc:
        return CheckResult(False, str(exc))
    finally:
        await client.aclose()


BUILDERS["loki"] = build

TYPE = ConnectorType(
    runs_in="agent",
    name="loki",
    label="Loki",
    description="LogQL log search for the diagnosis agent, capped by time window and lines.",
    config_model=LokiConfig,
    secret_fields=("token",),
    writes=False,
    test=test,
)

TOOLS = [
    Tool(
        "loki_query",
        "Search logs with LogQL, newest first. A query that starts with a pipeline "
        '(|= "ERROR", |~ "timeout|refused") runs on the service\'s own streams.',
        schema({"query": {"type": "string", "description": "LogQL, or a pipeline for the service"},
                "minutes": {"type": "integer", "description": "Window, default 60"},
                "limit": {"type": "integer", "description": "Lines, 1-200, default 100"},
                "connector": connector_arg("Loki")}, ["query"]),
        query,
        connector_type="loki",
        label="Searched Loki logs",
    ),
]  # fmt: skip
