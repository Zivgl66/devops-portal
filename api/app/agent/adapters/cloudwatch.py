"""Amazon CloudWatch, read-only: Logs Insights queries over allowlisted log groups, and metric
statistics. Shares credentials handling with the aws adapter."""

import asyncio
import math
import time
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatch
from typing import Any

from pydantic import Field

from app.agent.adapters.aws import AwsBase, AwsClients
from app.agent.core import (
    BUILDERS,
    Tool,
    ToolContext,
    ToolError,
    as_text,
    clamp,
    connector_arg,
    schema,
)
from app.connectors.types import CheckResult, ConnectorType

MAX_GROUPS = 10
VALUE_CHARS = 500


def _clock() -> float:  # patched in tests
    return time.monotonic()


STATS = ("Average", "Sum", "Minimum", "Maximum", "SampleCount")


class CloudWatchConfig(AwsBase):
    log_groups: list[str] = Field(
        default_factory=lambda: ["*"], description="Log groups the agent may query (globs)"
    )
    metric_namespaces: list[str] = Field(
        default_factory=lambda: ["AWS/*"], description="Metric namespaces it may read (globs)"
    )
    max_minutes: int = Field(1440, ge=5, le=20160, description="Widest window a query may cover")
    query_wait_seconds: int = Field(25, ge=5, le=60, description="How long to wait for a query")


def build(config: CloudWatchConfig, secrets: dict[str, str], transport: Any = None) -> AwsClients:
    return AwsClients(config, secrets, transport)


def _groups(ctx: ToolContext, config: CloudWatchConfig, given: Any) -> list[str]:
    mapped = ctx.mapping("cloudwatch")
    groups = [g for g in (given or (mapped.log_groups if mapped else [])) if g]
    if not groups:
        raise ToolError("which log groups? the service has no CloudWatch mapping")
    if len(groups) > MAX_GROUPS:
        raise ToolError(f"at most {MAX_GROUPS} log groups per query")
    for g in groups:
        if not any(fnmatch(g, p) for p in config.log_groups):
            raise ToolError(f"log group {g!r} is not in this connector's allowlist")
    return groups


async def logs_insights(ctx: ToolContext, a: dict[str, Any]) -> str:
    clients, config = ctx.client("cloudwatch", a.get("connector"))
    groups = _groups(ctx, config, a.get("log_groups"))
    q = (a.get("query") or "").strip()
    if not q:
        raise ToolError("query is required (Logs Insights syntax)")
    minutes = clamp(a.get("minutes"), 1, config.max_minutes, 60)
    limit = clamp(a.get("limit"), 1, 100, 50)
    end = int(time.time())
    started = await clients.call("logs", "start_query", logGroupNames=groups,
                                 startTime=end - minutes * 60, endTime=end, queryString=q,
                                 limit=limit)  # fmt: skip
    query_id = started["queryId"]
    deadline = _clock() + config.query_wait_seconds
    while True:
        res = await clients.call("logs", "get_query_results", queryId=query_id)
        status = res.get("status")
        if status not in ("Scheduled", "Running"):
            break
        if _clock() > deadline:
            await clients.call("logs", "stop_query", queryId=query_id)
            status = "Timeout (stopped; partial results)"
            break
        await asyncio.sleep(1)
    rows = [
        {f["field"]: str(f.get("value", ""))[:VALUE_CHARS] for f in row if f.get("field") != "@ptr"}
        for row in res.get("results") or []
    ][:limit]
    stats = res.get("statistics") or {}
    return as_text({"log_groups": groups, "query": q, "minutes": minutes, "status": status,
                    "records_matched": stats.get("recordsMatched"), "rows": rows})  # fmt: skip


async def metric(ctx: ToolContext, a: dict[str, Any]) -> str:
    clients, config = ctx.client("cloudwatch", a.get("connector"))
    namespace, name = (a.get("namespace") or "").strip(), (a.get("metric") or "").strip()
    if not namespace or not name:
        raise ToolError("namespace and metric are required, e.g. AWS/ApplicationELB / "
                        "HTTPCode_Target_5XX_Count")  # fmt: skip
    if not any(fnmatch(namespace, p) for p in config.metric_namespaces):
        raise ToolError(f"namespace {namespace!r} is not in this connector's allowlist")
    stat = a.get("stat") or "Average"
    if stat not in STATS:
        raise ToolError(f"stat must be one of {', '.join(STATS)}")
    dims = a.get("dimensions") or {}
    if not isinstance(dims, dict) or len(dims) > 10:
        raise ToolError("dimensions must be an object of up to 10 name: value pairs")
    minutes = clamp(a.get("minutes"), 5, config.max_minutes, 60)
    period = max(60, math.ceil(minutes * 60 / 200 / 60) * 60)
    end = datetime.now(UTC)
    res = await clients.call(
        "cloudwatch", "get_metric_statistics", Namespace=namespace, MetricName=name,
        Dimensions=[{"Name": k, "Value": str(v)} for k, v in dims.items()],
        StartTime=end - timedelta(minutes=minutes), EndTime=end, Period=period,
        Statistics=[stat],
    )  # fmt: skip
    points = sorted(res.get("Datapoints") or [], key=lambda p: p["Timestamp"])
    values = [p.get(stat) for p in points if p.get(stat) is not None]
    stride = max(1, len(points) // 12)
    return as_text({
        "metric": f"{namespace} {name} {stat}", "dimensions": dims, "minutes": minutes,
        "period_s": period, "points": len(values),
        "min": min(values, default=None), "max": max(values, default=None),
        "last": values[-1] if values else None,
        "samples": [[p["Timestamp"].strftime("%H:%M"), p.get(stat)] for p in points[::stride]][:13],
    })  # fmt: skip


async def test(_: Any, config: Any, secrets: dict[str, str]) -> CheckResult:
    assert isinstance(config, CloudWatchConfig)
    clients = BUILDERS["cloudwatch"](config, secrets, None)
    try:
        res = await clients.call("logs", "describe_log_groups", limit=50)
        names = [g["logGroupName"] for g in res.get("logGroups") or []]
        allowed = [n for n in names if any(fnmatch(n, p) for p in config.log_groups)]
        return CheckResult(True, f"CloudWatch Logs: {len(allowed)} of the first {len(names)} "
                                 "log groups are allowed")  # fmt: skip
    except ToolError as exc:
        return CheckResult(False, str(exc))
    finally:
        await clients.aclose()


BUILDERS["cloudwatch"] = build

TYPE = ConnectorType(
    runs_in="agent",
    name="cloudwatch",
    label="CloudWatch",
    description="Logs Insights over allowlisted log groups and metric statistics for the "
    "diagnosis agent. Credentials as for AWS (role / IRSA, or an access key).",
    config_model=CloudWatchConfig,
    secret_fields=("access_key_id", "secret_access_key", "session_token"),
    writes=False,
    test=test,
)

TOOLS = [
    Tool(
        "cloudwatch_logs_insights",
        "Run a CloudWatch Logs Insights query, e.g. 'fields @timestamp, @message | filter "
        "@message like /ERROR/ | sort @timestamp desc | limit 20'. Without log_groups it uses "
        "the service's.",
        schema({"query": {"type": "string", "description": "Logs Insights query"},
                "log_groups": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
                "minutes": {"type": "integer", "description": "Window, default 60"},
                "limit": {"type": "integer", "description": "Rows, 1-100, default 50"},
                "connector": connector_arg("CloudWatch")}, ["query"]),
        logs_insights,
        connector_type="cloudwatch",
        label="Queried CloudWatch Logs",
    ),
    Tool(
        "cloudwatch_metric",
        "Statistics for one CloudWatch metric over the last N minutes (min, max, last, ~12 "
        "samples), e.g. AWS/ApplicationELB HTTPCode_Target_5XX_Count Sum by LoadBalancer.",
        schema({"namespace": {"type": "string"}, "metric": {"type": "string"},
                "dimensions": {"type": "object", "description": "Dimension name: value"},
                "stat": {"type": "string", "enum": list(STATS)},
                "minutes": {"type": "integer", "description": "Window, default 60"},
                "connector": connector_arg("CloudWatch")}, ["namespace", "metric"]),
        metric,
        connector_type="cloudwatch",
        label="Read a CloudWatch metric",
    ),
]  # fmt: skip
