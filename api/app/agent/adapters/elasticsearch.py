"""Elasticsearch / OpenSearch, read-only: log search over an index allowlist, size-capped."""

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
    clamp,
    connector_arg,
    schema,
)
from app.connectors.types import CheckResult, ConnectorType

MESSAGE_CHARS = 500


class ElasticsearchConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str = Field(description="Cluster URL, e.g. https://es.example:9200")
    verify_tls: bool = Field(True, description="Verify the server's certificate")
    username: str = Field("", description="Basic auth user; empty = use the api_key secret")
    indices: list[str] = Field(
        default_factory=lambda: ["logs-*"],
        description="Index patterns the agent may search (globs; hidden .indices need an "
        "explicit entry)",
    )
    timestamp_field: str = Field("@timestamp", max_length=100)
    message_field: str = Field("message", max_length=100)


def build(
    config: ElasticsearchConfig, secrets: dict[str, str], transport: Any = None
) -> HttpSource:
    headers: dict[str, str] = {}
    basic = None
    if config.username:
        basic = (config.username, secrets.get("password", ""))
    elif secrets.get("api_key"):
        headers["Authorization"] = f"ApiKey {secrets['api_key']}"
    return HttpSource(config.base_url, name="Elasticsearch", headers=headers, auth=basic,
                      verify=config.verify_tls, transport=transport)  # fmt: skip


def allowed_index(index: str, patterns: list[str]) -> str:
    parts = [p.strip() for p in index.split(",") if p.strip()]
    if not parts:
        raise ToolError("which index? the service has no Elasticsearch mapping")
    for part in parts:
        if part.startswith(("-", "_")) or "/" in part or "?" in part:
            raise ToolError(f"invalid index {part!r}")
        ok = any(fnmatch(part, p) for p in patterns)
        if part.startswith(".") and not any(p.startswith(".") for p in patterns):
            ok = False
        if not ok:
            raise ToolError(f"index {part!r} is not in this connector's allowlist "
                            f"({', '.join(patterns)})")  # fmt: skip
    return ",".join(parts)


def _get(doc: dict[str, Any], dotted: str) -> Any:
    if dotted in doc:
        return doc[dotted]
    cur: Any = doc
    for key in dotted.split("."):
        if not isinstance(cur, dict) or key not in cur:
            return None
        cur = cur[key]
    return cur


async def search(ctx: ToolContext, a: dict[str, Any]) -> str:
    client, config = ctx.client("elasticsearch", a.get("connector"))
    mapped = ctx.mapping("elasticsearch")
    index = allowed_index(a.get("index") or (mapped.index if mapped else ""), config.indices)
    minutes = clamp(a.get("minutes"), 1, 1440, 60)
    size = clamp(a.get("size"), 1, 50, 20)
    q = (a.get("query") or "").strip() or "*"
    filters: list[dict[str, Any]] = [
        {"range": {config.timestamp_field: {"gte": f"now-{minutes}m"}}}
    ]
    if mapped and mapped.filter and not a.get("index"):
        filters.append({"query_string": {"query": mapped.filter}})
    body = {
        "size": size,
        "track_total_hits": True,
        "sort": [{config.timestamp_field: {"order": "desc", "unmapped_type": "date"}}],
        "query": {"bool": {"filter": filters,
                           "must": [{"query_string": {"query": q, "lenient": True}}]}},
    }  # fmt: skip
    resp = await client.request("POST", f"/{index}/_search", json=body,
                                params={"ignore_unavailable": "true"})  # fmt: skip
    hits = (resp or {}).get("hits") or {}
    total = hits.get("total")
    total = total.get("value") if isinstance(total, dict) else total
    docs = []
    for h in hits.get("hits") or []:
        src = h.get("_source") or {}
        message = _get(src, config.message_field) or _get(src, "log.original") or ""
        docs.append({
            "time": _get(src, config.timestamp_field),
            "index": h.get("_index"),
            "level": _get(src, "log.level") or _get(src, "level"),
            "service": _get(src, "service.name") or _get(src, "kubernetes.labels.app"),
            "pod": _get(src, "kubernetes.pod.name") or _get(src, "host.name"),
            "message": str(message)[:MESSAGE_CHARS],
        })  # fmt: skip
    return as_text({"index": index, "query": q, "minutes": minutes, "total": total,
                    "shown": len(docs), "hits": docs})  # fmt: skip


async def test(_: Any, config: BaseModel, secrets: dict[str, str]) -> CheckResult:
    assert isinstance(config, ElasticsearchConfig)
    client = BUILDERS["elasticsearch"](config, secrets, None)
    try:
        info = await client.get("/")
        version = info.get("version") or {}
        flavor = version.get("distribution") or "elasticsearch"
        return CheckResult(True, f"{flavor} {version.get('number', '?')} "
                                 f"(cluster {info.get('cluster_name', '?')})")  # fmt: skip
    except SourceError as exc:
        return CheckResult(False, str(exc))
    finally:
        await client.aclose()


BUILDERS["elasticsearch"] = build

TYPE = ConnectorType(
    runs_in="agent",
    name="elasticsearch",
    label="Elasticsearch / OpenSearch",
    description="Log search over an index allowlist for the diagnosis agent (size-capped). An "
    "API key (or user) with read on those indices only.",
    config_model=ElasticsearchConfig,
    secret_fields=("api_key", "password"),
    writes=False,
    test=test,
)

TOOLS = [
    Tool(
        "es_search",
        "Search logs in Elasticsearch/OpenSearch with a Lucene query string (e.g. "
        'level:ERROR AND message:"timeout"), newest first. Without an index it searches the '
        "service's own index and filter.",
        schema({"query": {"type": "string", "description": "Lucene query string; * = all"},
                "index": {"type": "string", "description": "Index; omit for the service's"},
                "minutes": {"type": "integer", "description": "Window, default 60"},
                "size": {"type": "integer", "description": "Hits, 1-50, default 20"},
                "connector": connector_arg("Elasticsearch")}, ["query"]),
        search,
        connector_type="elasticsearch",
        label="Searched Elasticsearch",
    ),
]  # fmt: skip
