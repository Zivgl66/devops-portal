"""The agent's adapters against scripts/fake_ops.py: end to end through the run loop with
the fake LLM, plus each type's connection test."""

import httpx
import pytest

from app.agent import runner
from app.agent.core import ToolContext, ToolError
from app.agent.infra import ServiceInfra
from app.agent.tools import TOOLS
from app.connectors.store import Resolved
from app.connectors.types import REGISTRY
from scripts import fake_ops
from tests.conftest import make_settings
from tests.test_agent import add_cluster, kube, start, state  # noqa: F401

OPS = "http://fake-ops"


def ops() -> httpx.ASGITransport:
    return httpx.ASGITransport(app=fake_ops.app)


TRANSPORTS = {
    k: ops()
    for k in ("argocd", "jenkins", "prometheus", "loki", "elasticsearch", "nexus_iq",
              "bitbucket", "azure_devops")
}  # fmt: skip


async def add_connector(actors, kind: str, config: dict, secrets: dict, name: str = "") -> None:
    resp = await actors.call("admin", "POST", "/api/admin/connectors", json={
        "name": name or kind, "type": kind, "config": config, "secrets": secrets,
    })  # fmt: skip
    assert resp.status_code == 201, resp.text


async def mapped_ticket(actors, infra: dict, title: str = "Checkout is down") -> str:
    resp = await actors.call("admin", "POST", "/api/admin/services",
                             json={"name": f"svc {title}", "infra": infra})  # fmt: skip
    assert resp.status_code == 201, resp.text
    resp = await actors.call("user", "POST", "/api/tickets", json={
        "type": "problem", "title": title, "service_id": resp.json()["id"],
        "fields": {"environment": "staging", "impact": "degraded"},
    })  # fmt: skip
    assert resp.status_code == 201, resp.text
    return resp.json()["key"]


async def run(app, db, actors, key: str) -> dict:
    await start(actors, key)
    async with db() as s:
        run_id = await runner.claim_next(s)
        assistant = await app.state.runtime.get_assistant(s)
    await runner.run_agent(db, app.state.settings, assistant, run_id, kube_transport=kube(),
                           transports=TRANSPORTS)  # fmt: skip
    return (await state(actors, key))["runs"][0]


def step(run: dict, tool: str) -> dict:
    return next(s for s in run["steps"] if s["tool"] == tool)


async def check(kind: str, config: dict, secrets: dict) -> tuple[bool, str]:
    """A connector type's test(), with the fake systems as transport."""
    kt = REGISTRY[kind]
    from app.agent.core import BUILDERS

    real = BUILDERS[kind]
    BUILDERS[kind] = lambda c, s, t=None: real(c, s, ops())
    try:
        result = await kt.test(make_settings(), kt.config_model.model_validate(config), secrets)
    finally:
        BUILDERS[kind] = real
    return result.ok, result.message


# --- Argo CD ------------------------------------------------------------------------------------


async def test_argocd_app_status(env, db):
    actors, app = env
    await add_connector(actors, "argocd", {"base_url": f"{OPS}/argocd"}, {"token": "t0k"})
    key = await mapped_ticket(actors, {"argocd": {"app": "checkout-api"}})
    result = await run(app, db, actors, key)
    s = step(result, "argocd_app_status")
    assert not s["is_error"]
    assert '"health": "Degraded"' in s["output"] and "progress deadline" in s["output"]
    assert "argocd: health Degraded" in result["result"]


async def test_argocd_with_kubernetes(env, db):
    """Several mapped systems: the agent looks at each and still goes deep on the cluster."""
    actors, app = env
    await add_cluster(actors)
    await add_connector(actors, "argocd", {"base_url": f"{OPS}/argocd"}, {"token": "t0k"})
    key = await mapped_ticket(actors, {
        "argocd": {"app": "checkout-api"},
        "kubernetes": {"namespace": "shop", "label_selector": "app=checkout-api"},
    })  # fmt: skip
    result = await run(app, db, actors, key)
    assert step(result, "k8s_list_pods")["input"]["label_selector"] == "app=checkout-api"
    assert step(result, "k8s_pod_logs")["input"]["previous"] is True
    assert "argocd: health Degraded" in result["result"]
    assert "PAYMENTS_API_URL" in result["result"]


async def test_argocd_allowlist_and_errors(env, db):
    actors, app = env
    await add_connector(actors, "argocd", {"base_url": f"{OPS}/argocd", "apps": ["billing-*"]},
                        {"token": "t0k"})  # fmt: skip
    key = await mapped_ticket(actors, {"argocd": {"app": "checkout-api"}})
    s = step(await run(app, db, actors, key), "argocd_app_status")
    assert s["is_error"] and "allowlist" in s["output"]


@pytest.mark.parametrize(
    ("token", "ok", "text"),
    [("t0k", True, "1 applications"), ("forbidden", False, "not allowed (403)")],
)
async def test_argocd_connection_test(token, ok, text):
    result = await check("argocd", {"base_url": f"{OPS}/argocd"}, {"token": token})
    assert result[0] is ok and text in result[1]


def tool_ctx(kind: str, config: dict, secrets: dict, infra: dict | None = None) -> ToolContext:
    """A bare ToolContext with one connector, for calling a tool with explicit arguments."""
    kt = REGISTRY[kind]
    conn = Resolved(kind, kind, "ui", True, kt.config_model.model_validate(config), secrets)
    return ToolContext(None, None, None, ServiceInfra.model_validate(infra or {}), "OPS",
                       connectors={kind: [conn]}, transports={kind: ops()})  # fmt: skip


async def call(ctx: ToolContext, name: str, args: dict) -> str:
    tool = next(t for t in TOOLS if t.name == name)
    try:
        return await tool.run(ctx, args)
    finally:
        await ctx.aclose()


# --- Jenkins ------------------------------------------------------------------------------------

JENKINS = {"base_url": f"{OPS}/jenkins"}
JENKINS_SECRETS = {"user": "portal-agent", "api_token": "t0k"}


async def test_jenkins_build_and_console_in_a_run(env, db):
    actors, app = env
    await add_connector(actors, "jenkins", JENKINS, JENKINS_SECRETS)
    key = await mapped_ticket(actors, {"jenkins": {"job": "shop/checkout-api/main"}},
                              title="Nexus IQ flags a CVE in checkout")  # fmt: skip
    result = await run(app, db, actors, key)
    build = step(result, "jenkins_build")["output"]
    assert '"result": "UNSTABLE"' in build and '"build": 42' in build
    assert "Nexus IQ policy evaluation" in build and "#41 SUCCESS" in build
    assert "drop PAYMENTS_API_URL" in build
    console = step(result, "jenkins_console_tail")
    assert console["input"] == {"lines": 80}
    assert "Nexus IQ reports: https://iq.example/ui/links/" in console["output"]
    assert "earlier lines not shown" in console["output"]
    assert "nexus iq report: https://iq.example" in result["result"]


async def test_jenkins_explicit_build_allowlist_and_paths():
    infra = {"jenkins": {"job": "shop/checkout-api/main"}}
    out = await call(tool_ctx("jenkins", JENKINS, JENKINS_SECRETS, infra), "jenkins_build",
                     {"build": "lastSuccessfulBuild"})  # fmt: skip
    assert '"build": 41' in out and '"result": "SUCCESS"' in out
    out = await call(tool_ctx("jenkins", JENKINS, JENKINS_SECRETS, infra), "jenkins_console_tail",
                     {"build": "41", "lines": 5})  # fmt: skip
    assert "Finished: SUCCESS" in out and "Nexus IQ reports" not in out

    limited = {**JENKINS, "read_jobs": ["platform/*"]}
    with pytest.raises(ToolError, match="allowlist"):
        await call(tool_ctx("jenkins", limited, JENKINS_SECRETS, infra), "jenkins_build", {})
    for bad in ({"job": "../../script"}, {"build": "1; rm"}):
        with pytest.raises(ToolError, match="invalid job path|build must be"):
            await call(tool_ctx("jenkins", JENKINS, JENKINS_SECRETS, infra), "jenkins_build", bad)
    with pytest.raises(ToolError, match="not found"):
        await call(tool_ctx("jenkins", JENKINS, JENKINS_SECRETS, infra), "jenkins_build",
                   {"build": "7"})  # fmt: skip
    with pytest.raises(ToolError, match="no Jenkins mapping"):
        await call(tool_ctx("jenkins", JENKINS, JENKINS_SECRETS), "jenkins_build", {})


@pytest.mark.parametrize(
    ("token", "ok", "text"),
    [("t0k", True, "signed in as portal-agent; 2 top-level jobs"),
     ("forbidden", False, "not allowed (403)")],
)  # fmt: skip
async def test_jenkins_connection_test(token, ok, text):
    result = await check("jenkins", JENKINS, {"user": "portal-agent", "api_token": token})
    assert result[0] is ok and text in result[1]


# --- Prometheus / Loki --------------------------------------------------------------------------

PROM = {"base_url": f"{OPS}/prometheus"}
LOKI = {"base_url": f"{OPS}/loki", "tenant": "shop"}
PROM_INFRA = {"prometheus": {"selector": 'namespace="shop",app="checkout-api"'}}
LOKI_INFRA = {"loki": {"selector": '{namespace="shop",app="checkout-api"}'}}


async def test_prometheus_and_loki_in_a_run(env, db):
    actors, app = env
    await add_connector(actors, "prometheus", PROM, {"token": "t0k"})
    await add_connector(actors, "loki", LOKI, {"token": "t0k"})
    key = await mapped_ticket(actors, {**PROM_INFRA, **LOKI_INFRA})
    result = await run(app, db, actors, key)
    alerts = step(result, "prometheus_alerts")["output"]
    # the service's own alerts come first, the unrelated billing one last
    assert alerts.index("KubePodCrashLooping") < alerts.index("DiskWillFillIn4Hours")
    assert '"matches_service": true' in alerts
    logs = step(result, "loki_query")
    assert logs["output"].startswith('{namespace="shop",app="checkout-api"} |= "ERROR" over 60 min')
    assert "PAYMENTS_API_URL" in logs["output"] and "INFO" not in logs["output"]
    assert 'alert: "alertname": "KubePodCrashLooping"' in result["result"]
    assert "loki: ERROR config" in result["result"], result["result"]


async def test_prometheus_queries():
    ctx = lambda: tool_ctx("prometheus", PROM, {"token": "t0k"}, PROM_INFRA)  # noqa: E731
    out = await call(
        ctx(),
        "prometheus_query",
        {"query": "sum(kube_pod_container_status_restarts_total{{{selector}}})"},
    )
    assert 'namespace=\\"shop\\",app=\\"checkout-api\\"' in out and '"value": "14"' in out
    out = await call(ctx(), "prometheus_query", {"query": "series_flood"})
    assert '"series": 45' in out and "first 30 of 45" in out
    out = await call(
        ctx(),
        "prometheus_query_range",
        {"query": "rate(http_errors{{{selector}}}[5m])", "minutes": 100000},
    )
    assert '"minutes": 1440' in out  # capped at max_range_hours (24h)
    assert '"min": 0.001' in out and '"last": 0.97' in out and '"step_seconds": 361' in out
    with pytest.raises(ToolError, match="parse error"):
        await call(ctx(), "prometheus_query", {"query": "sum(up"})
    with pytest.raises(ToolError, match="no Prometheus selector"):
        await call(tool_ctx("prometheus", PROM, {}), "prometheus_query", {"query": "{{selector}}"})


async def test_loki_queries():
    ctx = lambda: tool_ctx("loki", LOKI, {"token": "t0k"}, LOKI_INFRA)  # noqa: E731
    out = await call(ctx(), "loki_query", {"query": "", "minutes": 1, "limit": 3})
    assert ": 3 lines (newest first)" in out and "[namespace=shop,app=checkout-api" in out
    out = await call(ctx(), "loki_query", {"query": 'count_over_time({app="x"}[5m])'})
    assert '"last": "38"' in out
    with pytest.raises(ToolError, match="stream selector"):
        await call(ctx(), "loki_query", {"query": "ERROR"})
    with pytest.raises(ToolError, match="no Loki selector"):
        await call(tool_ctx("loki", LOKI, {}), "loki_query", {"query": '|= "x"'})


@pytest.mark.parametrize(
    ("kind", "config", "text"),
    [("prometheus", PROM, "Prometheus 2.55.0-fake; 12 targets"),
     ("loki", LOKI, "Loki: 5 labels (app, container")],
)  # fmt: skip
async def test_prometheus_loki_connection_tests(kind, config, text):
    ok, message = await check(kind, config, {"token": "t0k"})
    assert ok and text in message
    ok, message = await check(kind, {**config, "username": "u"}, {"token": "forbidden"})
    assert not ok and "not allowed (403)" in message


# --- Elasticsearch ------------------------------------------------------------------------------

ES = {"base_url": f"{OPS}/elasticsearch", "indices": ["logs-*"]}
ES_INFRA = {"elasticsearch": {"index": "logs-shop-*", "filter": 'service.name:"checkout-api"'}}


async def test_elasticsearch_in_a_run(env, db):
    actors, app = env
    await add_connector(actors, "elasticsearch", ES, {"api_key": "REDACTED"})
    key = await mapped_ticket(actors, ES_INFRA)
    result = await run(app, db, actors, key)
    s = step(result, "es_search")
    assert s["input"]["query"] == "level:ERROR"
    assert '"total": 38' in s["output"] and '"shown": 20' in s["output"]
    assert "required variable PAYMENTS_API_URL" in s["output"]
    assert "elasticsearch: config: required variable PAYMENTS_API_URL" in result["result"]


async def test_elasticsearch_allowlist_and_caps():
    ctx = lambda cfg=ES: tool_ctx("elasticsearch", cfg, {"api_key": "k"}, ES_INFRA)  # noqa: E731
    out = await call(ctx(), "es_search", {"query": "*", "size": 500, "minutes": 5})
    assert '"shown": 50' in out and '"total": 152' in out and '"minutes": 5' in out
    for index, msg in (("billing-*", "allowlist"), (".security", "allowlist"),
                       ("logs-*,secrets", "allowlist"), ("_all", "invalid index")):  # fmt: skip
        with pytest.raises(ToolError, match=msg):
            await call(ctx(), "es_search", {"query": "*", "index": index})
    with pytest.raises(ToolError, match="not found"):
        await call(ctx({**ES, "indices": ["*"]}), "es_search", {"query": "*", "index": "metrics"})


@pytest.mark.parametrize(
    ("config", "secrets", "ok", "text"),
    [(ES, {"api_key": "k"}, True, "elasticsearch 8.15.0 (cluster logs-prod)"),
     ({**ES, "username": "reader"}, {"password": "forbidden"}, False, "not allowed (403)")],
)  # fmt: skip
async def test_elasticsearch_connection_test(config, secrets, ok, text):
    result = await check("elasticsearch", config, secrets)
    assert result[0] is ok and text in result[1]
