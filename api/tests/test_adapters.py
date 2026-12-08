"""The agent's adapters against scripts/fake_ops.py: end to end through the run loop with
the fake LLM, plus each type's connection test."""

import secrets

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
    await add_connector(actors, "elasticsearch", ES, {"api_key": secrets.token_hex(4)})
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


# --- CloudWatch / AWS (boto3 with botocore's Stubber; never reaches AWS) -------------------------


class Stubs:
    """A factory of stubbed boto3 clients: queue responses per service, then hand it in as the
    connector's transport."""

    def __init__(self) -> None:
        import boto3
        from botocore.stub import Stubber

        self.clients: dict = {}
        self.stubbers: dict = {}
        for service in ("logs", "cloudwatch", "ecs", "sts", "ec2"):
            c = boto3.client(service, region_name="eu-west-1", aws_access_key_id="x",
                             aws_secret_access_key="y")  # fmt: skip
            self.clients[service] = c
            self.stubbers[service] = Stubber(c)
            self.stubbers[service].activate()

    def __call__(self, service: str):
        return self.clients[service]

    def add(self, service: str, method: str, response: dict, expected: dict | None = None):
        self.stubbers[service].add_response(method, response, expected)

    def error(self, service: str, method: str, code: str, message: str):
        self.stubbers[service].add_client_error(method, code, message)

    def done(self):
        for s in self.stubbers.values():
            s.assert_no_pending_responses()


def aws_ctx(kind: str, config: dict, stubs: Stubs, infra: dict | None = None) -> ToolContext:
    ctx = tool_ctx(kind, config, {}, infra)
    ctx.transports[kind] = stubs
    return ctx


CW = {"region": "eu-west-1", "log_groups": ["/ecs/shop/*"]}
CW_INFRA = {"cloudwatch": {"log_groups": ["/ecs/shop/checkout-api"]}}


async def test_cloudwatch_logs_insights(monkeypatch):
    from botocore.stub import ANY

    monkeypatch.setattr("app.agent.adapters.cloudwatch.asyncio.sleep", _no_sleep)
    stubs = Stubs()
    stubs.add(
        "logs",
        "start_query",
        {"queryId": "q1"},
        {
            "logGroupNames": ["/ecs/shop/checkout-api"],
            "startTime": ANY,
            "endTime": ANY,
            "queryString": "fields @message | filter @message like /ERROR/",
            "limit": 50,
        },
    )
    stubs.add("logs", "get_query_results", {"status": "Running", "results": []})
    stubs.add("logs", "get_query_results", {"status": "Complete", "statistics": {
        "recordsMatched": 76.0}, "results": [[
            {"field": "@timestamp", "value": "2026-12-07 10:59:00.000"},
            {"field": "@message", "value": "ERROR config: PAYMENTS_API_URL is not set"},
            {"field": "@ptr", "value": "abc"}]]})  # fmt: skip
    out = await call(aws_ctx("cloudwatch", CW, stubs, CW_INFRA), "cloudwatch_logs_insights",
                     {"query": "fields @message | filter @message like /ERROR/"})  # fmt: skip
    stubs.done()
    assert '"status": "Complete"' in out and "PAYMENTS_API_URL" in out and "@ptr" not in out
    assert '"records_matched": 76.0' in out

    with pytest.raises(ToolError, match="allowlist"):
        await call(
            aws_ctx("cloudwatch", CW, Stubs()),
            "cloudwatch_logs_insights",
            {"query": "fields @message", "log_groups": ["/aws/rds/instance/ledger/error"]},
        )
    with pytest.raises(ToolError, match="no CloudWatch mapping"):
        await call(aws_ctx("cloudwatch", CW, Stubs()), "cloudwatch_logs_insights",
                   {"query": "fields @message"})  # fmt: skip

    stubs = Stubs()
    stubs.error("logs", "start_query", "AccessDeniedException", "not authorized: logs:StartQuery")
    with pytest.raises(ToolError, match="AccessDeniedException: not authorized"):
        await call(aws_ctx("cloudwatch", CW, stubs, CW_INFRA), "cloudwatch_logs_insights",
                   {"query": "fields @message"})  # fmt: skip


async def _no_sleep(_: float) -> None:
    return None


async def test_cloudwatch_logs_insights_times_out(monkeypatch):
    monkeypatch.setattr("app.agent.adapters.cloudwatch.asyncio.sleep", _no_sleep)
    clock = iter(range(0, 1000, 10))
    monkeypatch.setattr("app.agent.adapters.cloudwatch._clock", lambda: next(clock))
    stubs = Stubs()
    stubs.add("logs", "start_query", {"queryId": "q2"})
    for _ in range(3):
        stubs.add("logs", "get_query_results", {"status": "Running", "results": []})
    stubs.add("logs", "stop_query", {"success": True}, {"queryId": "q2"})
    out = await call(aws_ctx("cloudwatch", CW, stubs, CW_INFRA), "cloudwatch_logs_insights",
                     {"query": "fields @message"})  # fmt: skip
    assert "Timeout (stopped; partial results)" in out


async def test_cloudwatch_metric():
    from datetime import UTC, datetime

    stubs = Stubs()
    points = [{"Timestamp": datetime(2026, 12, 7, 9, m, tzinfo=UTC), "Sum": float(v)}
              for m, v in ((50, 0), (55, 1), (58, 40), (59, 37))]  # fmt: skip
    stubs.add("cloudwatch", "get_metric_statistics", {"Datapoints": points[::-1]})
    out = await call(aws_ctx("cloudwatch", CW, stubs), "cloudwatch_metric", {
        "namespace": "AWS/ApplicationELB", "metric": "HTTPCode_Target_5XX_Count",
        "dimensions": {"LoadBalancer": "app/shop/123"}, "stat": "Sum", "minutes": 60})  # fmt: skip
    assert '"max": 40.0' in out and '"last": 37.0' in out and '"period_s": 60' in out
    assert '"09:50"' in out
    with pytest.raises(ToolError, match="allowlist"):
        await call(aws_ctx("cloudwatch", CW, Stubs()), "cloudwatch_metric",
                   {"namespace": "Custom/Billing", "metric": "x"})  # fmt: skip


AWS = {"region": "eu-west-1"}


async def test_aws_describe():
    stubs = Stubs()
    stubs.add("ecs", "describe_services", {"services": [{
        "serviceName": "checkout", "status": "ACTIVE", "desiredCount": 3, "runningCount": 0,
        "events": [{"message": "(service checkout) is unable to consistently start tasks"}]}]},
        {"cluster": "prod", "services": ["checkout"]})  # fmt: skip
    out = await call(
        aws_ctx("aws", AWS, stubs),
        "aws_describe",
        {
            "operation": "ecs:DescribeServices",
            "params": {"cluster": "prod", "services": ["checkout"]},
        },
    )
    assert '"runningCount": 0' in out and "unable to consistently start" in out

    for op, msg in (("secretsmanager:GetSecretValue", "never readable"),
                    ("ssm:GetParameter", "secrets, keys or data"),
                    ("ecs:UpdateService", "only Describe/List/Get"),
                    ("ec2:DescribeVpcs", "not in this connector's allowlist"),
                    ("ecs", "service:Operation")):  # fmt: skip
        with pytest.raises(ToolError, match=msg):
            await call(aws_ctx("aws", AWS, Stubs()), "aws_describe", {"operation": op})
    wide = {**AWS, "operations": ["ecs:*"]}
    with pytest.raises(ToolError, match="has no operation DescribeNothing"):
        await call(aws_ctx("aws", wide, Stubs()), "aws_describe",
                   {"operation": "ecs:DescribeNothing"})  # fmt: skip
    # botocore validates parameters before sending (a real client; nothing reaches AWS)
    import boto3

    def plain(service: str):
        return boto3.client(service, region_name="eu-west-1", aws_access_key_id="x",
                            aws_secret_access_key="y")  # fmt: skip

    with pytest.raises(ToolError, match="bad parameters"):
        await call(aws_ctx("aws", wide, plain), "aws_describe",
                   {"operation": "ecs:DescribeServices", "params": {"nope": 1}})  # fmt: skip


def test_aws_config_rejects_malformed_operations():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        REGISTRY["aws"].config_model.model_validate({"operations": ["DescribeServices"]})


async def test_aws_connection_tests(monkeypatch):
    from app.agent.core import BUILDERS

    stubs = Stubs()
    stubs.add("sts", "get_caller_identity",
              {"Account": "123456789012", "Arn": "arn:aws:sts::123456789012:assumed-role/ro/x",
               "UserId": "AROA"})  # fmt: skip
    stubs.add(
        "logs",
        "describe_log_groups",
        {"logGroups": [{"logGroupName": "/ecs/shop/checkout-api"}, {"logGroupName": "/aws/rds/x"}]},
    )
    for kind in ("aws", "cloudwatch"):
        real = BUILDERS[kind]
        monkeypatch.setitem(BUILDERS, kind, lambda c, s, t=None, real=real: real(c, s, stubs))
    kt = REGISTRY["aws"]
    result = await kt.test(make_settings(), kt.config_model.model_validate(AWS), {})
    assert result.ok and "account 123456789012" in result.message
    kt = REGISTRY["cloudwatch"]
    result = await kt.test(make_settings(), kt.config_model.model_validate(CW), {})
    assert result.ok and "1 of the first 2 log groups" in result.message


# --- Nexus IQ -----------------------------------------------------------------------------------

IQ = {"base_url": f"{OPS}/nexus_iq"}
IQ_SECRETS = {"user": "portal-agent", "password": secrets.token_hex(6)}


async def test_nexus_iq_triage():
    infra = {"nexus_iq": {"application": "checkout-api"}}
    out = await call(tool_ctx("nexus_iq", IQ, IQ_SECRETS, infra), "nexus_iq_report", {})
    import json

    data = json.loads(out)
    assert data["stage"] == "build" and data["report"].endswith("/report/9f8e7d6c5b4a")
    assert data["counts"] == {"critical": 3, "severe": 1, "moderate": 0}
    assert data["by_owner"] == {"developer": 2, "devops": 1, "security": 1}
    by_component = {f["component"].split(" ")[0]: f for f in data["findings"]}
    log4j = by_component["org.apache.logging.log4j"]
    assert log4j["cve"] == "CVE-2021-44228, CVE-2021-45046" and log4j["threat"] == 10
    assert log4j["owner"] == "developer" and log4j["fix_version"] == "2.17.1"
    assert "parent dependency" in log4j["action"]
    assert by_component["openssl"]["owner"] == "devops"
    assert by_component["left-padder"]["owner"] == "security"
    assert by_component["left-padder"]["cve"] == "sonatype-2022-4521"
    assert by_component["com.fasterxml.jackson.core"]["fix_version"] == "2.12.6.1"
    assert "netty" not in out and "commons-text" not in out  # waived / below min_threat

    # a report link from a Jenkins console works without a mapping; min_threat can widen
    out = await call(tool_ctx("nexus_iq", IQ, IQ_SECRETS), "nexus_iq_report", {
        "report_url": "https://iq.example/ui/links/application/checkout-api/report/9f8e7d6c5b4a",
        "min_threat": 4})  # fmt: skip
    assert "commons-text" in out and '"owner": "developer"' in out

    for args, msg in (({"application": "billing-ledger"}, "no policy report yet"),
                      ({"application": "nope"}, "no application 'nope'"),
                      ({"stage": "prod"}, "stage must be one of")):  # fmt: skip
        with pytest.raises(ToolError, match=msg):
            await call(tool_ctx("nexus_iq", IQ, IQ_SECRETS, infra), "nexus_iq_report", args)
    with pytest.raises(ToolError, match="allowlist"):
        await call(tool_ctx("nexus_iq", {**IQ, "applications": ["billing-*"]}, IQ_SECRETS, infra),
                   "nexus_iq_report", {})  # fmt: skip


async def test_nexus_iq_in_a_cve_run(env, db):
    """A CVE ticket: Jenkins shows the failing policy stage and the report link, Nexus IQ says
    who fixes what."""
    actors, app = env
    await add_connector(actors, "jenkins", JENKINS, JENKINS_SECRETS)
    await add_connector(actors, "nexus_iq", IQ, IQ_SECRETS, name="nexus-iq")
    key = await mapped_ticket(actors, {"jenkins": {"job": "shop/checkout-api/main"},
                                       "nexus_iq": {"application": "checkout-api"}},
                              title="Nexus IQ blocks checkout-api: critical CVE")  # fmt: skip
    result = await run(app, db, actors, key)
    assert [s["tool"] for s in result["steps"] if s["kind"] == "tool_call"][-3:] == [
        "jenkins_build",
        "jenkins_console_tail",
        "nexus_iq_report",
    ]
    assert "- CVE-2021-44228, CVE-2021-45046: developer" in result["result"]
    assert "- CVE-2023-0286: devops" in result["result"]


@pytest.mark.parametrize(
    ("config", "password", "ok", "text"),
    [(IQ, "p", True, "Nexus IQ: 2 of 2 applications allowed"),
     ({**IQ, "applications": ["checkout-*"]}, "p", True, "1 of 2"),
     (IQ, "forbidden", False, "not allowed (403)")],
)  # fmt: skip
async def test_nexus_iq_connection_test(config, password, ok, text):
    result = await check("nexus_iq", config, {"user": "u", "password": password})
    assert result[0] is ok and text in result[1]
