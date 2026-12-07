"""Stand-ins for the systems the diagnosis agent reads (and, with approval, writes to).

One app, one path prefix per system, all telling the same story as scripts/fake_k8s.py: the
`checkout-api` service crash-loops since revision a1b2c3d (09:58), which dropped the
PAYMENTS_API_URL setting; its image also carries a vulnerable library that Nexus IQ flags.

    uvicorn scripts.fake_ops:app --port 8034

    /argocd     Argo CD API (applications)
    /jenkins    Jenkins (job shop/checkout-api/main: #41 ok, #42 UNSTABLE on Nexus IQ, deployed)
    /prometheus Prometheus HTTP API (crash-loop and error-budget alerts firing)
    /loki       Loki (checkout-api's crash log, password included)
    /elasticsearch  the same log as Elasticsearch documents (index logs-shop-*)
    /aws        CloudWatch Logs (Logs Insights) over boto3's JSON protocol
    /nexus_iq   Nexus IQ (checkout-api's build report: jackson, openssl, log4j...)
    ...         (more systems are mounted below as they are built)

Any bearer token / basic password is accepted except "forbidden" (403).
"""

import base64
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse

app = FastAPI(title="fake ops systems")

NOW = "2026-12-07T10:00:00Z"
BAD_REV = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
GOOD_REV = "0f9e8d7c6b5a49382716051f4e3d2c1b0a998877"


def auth(authorization: str | None) -> None:
    if not authorization:
        raise HTTPException(401, "Unauthorized")
    scheme, _, value = authorization.partition(" ")
    secret = value
    if scheme.lower() == "basic":
        secret = base64.b64decode(value).decode().partition(":")[2]
    if secret == "forbidden":
        raise HTTPException(403, "forbidden")


# --- Argo CD --------------------------------------------------------------------------------

argocd = FastAPI()

APPS: dict[str, dict[str, Any]] = {
    "checkout-api": {
        "metadata": {"name": "checkout-api", "namespace": "argocd"},
        "spec": {
            "project": "shop",
            "source": {"repoURL": "https://git.example/shop/checkout-api.git",
                       "targetRevision": "main", "path": "deploy"},
        },
        "status": {
            "sync": {"status": "Synced", "revision": BAD_REV},
            "health": {"status": "Degraded",
                       "message": "Deployment checkout-api exceeded its progress deadline"},
            "conditions": [],
            "operationState": {
                "phase": "Succeeded", "message": "successfully synced (all tasks run)",
                "startedAt": "2026-12-07T09:58:01Z", "finishedAt": "2026-12-07T09:58:09Z",
                "syncResult": {"resources": [
                    {"kind": "Deployment", "name": "checkout-api", "namespace": "shop",
                     "status": "Synced", "message": "deployment.apps/checkout-api configured"},
                    {"kind": "ConfigMap", "name": "checkout-api-env", "namespace": "shop",
                     "status": "Synced", "message": "configmap/checkout-api-env configured"},
                ]},
            },
            "resources": [
                {"kind": "Deployment", "name": "checkout-api", "namespace": "shop",
                 "status": "Synced", "health": {"status": "Degraded",
                 "message": "Deployment exceeded its progress deadline"}},
                {"kind": "ConfigMap", "name": "checkout-api-env", "namespace": "shop",
                 "status": "Synced"},
                {"kind": "Service", "name": "checkout-api", "namespace": "shop",
                 "status": "Synced", "health": {"status": "Healthy"}},
            ],
            "history": [
                {"revision": GOOD_REV, "deployedAt": "2026-12-06T15:20:00Z"},
                {"revision": BAD_REV, "deployedAt": "2026-12-07T09:58:09Z"},
            ],
        },
    },
}  # fmt: skip


@argocd.get("/api/version")
async def argocd_version(authorization: str | None = Header(None)) -> dict[str, str]:
    auth(authorization)
    return {"Version": "v2.13.0+fake"}


@argocd.get("/api/v1/applications")
async def argocd_apps(authorization: str | None = Header(None)) -> dict[str, Any]:
    auth(authorization)
    return {"items": [{"metadata": a["metadata"]} for a in APPS.values()]}


@argocd.get("/api/v1/applications/{name}")
async def argocd_app(name: str, authorization: str | None = Header(None)) -> dict[str, Any]:
    auth(authorization)
    if name not in APPS:
        raise HTTPException(404, f'applications.argoproj.io "{name}" not found')
    return APPS[name]


app.mount("/argocd", argocd)


# --- Jenkins --------------------------------------------------------------------------------

jenkins = FastAPI()

JOB = "shop/checkout-api/main"
IQ_REPORT = "https://iq.example/ui/links/application/checkout-api/report/9f8e7d6c5b4a"


def _console(number: int) -> str:
    noise = [f"[INFO] Downloaded from central: https://repo.example/maven2/lib{i}.jar (12 kB)"
             for i in range(150)]  # fmt: skip
    if number == 41:
        rev, msg, tail = GOOD_REV, "Bump checkout timeout to 5s", ["Finished: SUCCESS"]
    else:
        rev, msg = BAD_REV, "Read payments settings from vault (drop PAYMENTS_API_URL from env)"
        tail = [
            "[Pipeline] stage (Nexus IQ policy evaluation)",
            "Sonatype Nexus IQ: evaluating application checkout-api against stage build",
            "Policy violations: 1 critical, 2 severe, 0 moderate",
            f"The detailed report can be viewed online at {IQ_REPORT}",
            "WARNING: Nexus IQ found policy violations; marking the build UNSTABLE",
            "[Pipeline] stage (Deploy)",
            f"Pushed registry.example/shop/checkout-api:{rev[:7]}",
            f"Updated deploy/values.yaml image tag to {rev[:7]}; Argo CD will sync it",
            "Finished: UNSTABLE",
        ]
    return "\n".join([
        "Started by an SCM change",
        "Obtained Jenkinsfile from git https://git.example/shop/checkout-api.git",
        f"Checking out Revision {rev} (refs/remotes/origin/main)",
        f'Commit message: "{msg}"',
        "[Pipeline] stage (Build)",
        "[INFO] Scanning for projects...",
        *noise,
        "[INFO] BUILD SUCCESS",
        "[Pipeline] stage (Test)",
        "[INFO] Tests run: 214, Failures: 0, Errors: 0, Skipped: 3",
        *tail,
    ]) + "\n"  # fmt: skip


BUILDS: dict[int, dict[str, Any]] = {
    41: {"number": 41, "result": "SUCCESS", "building": False, "timestamp": 1765034400000,
         "duration": 312000, "url": "https://jenkins.example/job/shop/job/checkout-api/job/main/41/",
         "actions": [{"causes": [{"shortDescription": "Started by an SCM change"}]},
                     {"lastBuiltRevision": {"SHA1": GOOD_REV}}],
         "changeSets": [{"items": [{"commitId": GOOD_REV, "msg": "Bump checkout timeout to 5s",
                                    "author": {"fullName": "Dana Dev"}}]}]},
    42: {"number": 42, "result": "UNSTABLE", "building": False, "timestamp": 1765100820000,
         "duration": 298000, "url": "https://jenkins.example/job/shop/job/checkout-api/job/main/42/",
         "actions": [{"causes": [{"shortDescription": "Started by an SCM change"}]}, {},
                     {"parameters": [{"name": "DEPLOY", "value": True}]},
                     {"lastBuiltRevision": {"SHA1": BAD_REV}}],
         "changeSets": [{"items": [{"commitId": BAD_REV,
                                    "msg": "Read payments settings from vault (drop "
                                           "PAYMENTS_API_URL from env)",
                                    "author": {"fullName": "Sam Shipper"}}]}]},
}  # fmt: skip
ALIASES = {"lastBuild": 42, "lastCompletedBuild": 42, "lastSuccessfulBuild": 41,
           "lastFailedBuild": None, "lastUnstableBuild": 42}  # fmt: skip


def _build(job: str, number: str) -> dict[str, Any]:
    n = ALIASES.get(number) if number in ALIASES else int(number) if number.isdigit() else None
    if job != JOB or n not in BUILDS:
        raise HTTPException(404, "Not Found")
    return BUILDS[n]


@jenkins.get("/me/api/json")
async def jenkins_me(authorization: str | None = Header(None)) -> dict[str, str]:
    auth(authorization)
    return {"id": "portal-agent", "fullName": "Portal agent"}


@jenkins.get("/api/json")
async def jenkins_root(authorization: str | None = Header(None)) -> dict[str, Any]:
    auth(authorization)
    return {"jobs": [{"name": "shop"}, {"name": "platform"}]}


@jenkins.get("/job/{a}/job/{b}/job/{c}/api/json")
async def jenkins_job(a: str, b: str, c: str,
                      authorization: str | None = Header(None)) -> dict[str, Any]:  # fmt: skip
    auth(authorization)
    if f"{a}/{b}/{c}" != JOB:
        raise HTTPException(404, "Not Found")
    return {"lastSuccessfulBuild": {"number": 41}, "lastFailedBuild": None,
            "builds": [{"number": n, "result": BUILDS[n]["result"]} for n in (42, 41)]}  # fmt: skip


@jenkins.get("/job/{a}/job/{b}/job/{c}/{number}/api/json")
async def jenkins_build(a: str, b: str, c: str, number: str,
                        authorization: str | None = Header(None)) -> dict[str, Any]:  # fmt: skip
    auth(authorization)
    return _build(f"{a}/{b}/{c}", number)


@jenkins.get("/job/{a}/job/{b}/job/{c}/{number}/wfapi/describe")
async def jenkins_stages(a: str, b: str, c: str, number: str,
                         authorization: str | None = Header(None)) -> dict[str, Any]:  # fmt: skip
    auth(authorization)
    b_ = _build(f"{a}/{b}/{c}", number)
    stages = [("Build", "SUCCESS", 180000), ("Test", "SUCCESS", 90000)]
    if b_["number"] == 42:
        stages += [("Nexus IQ policy evaluation", "UNSTABLE", 20000), ("Deploy", "SUCCESS", 8000)]
    else:
        stages += [("Nexus IQ policy evaluation", "SUCCESS", 20000), ("Deploy", "SUCCESS", 8000)]
    return {"stages": [{"name": n, "status": s, "durationMillis": d} for n, s, d in stages]}


@jenkins.get("/job/{a}/job/{b}/job/{c}/{number}/consoleText")
async def jenkins_console(
    a: str, b: str, c: str, number: str, authorization: str | None = Header(None)
) -> PlainTextResponse:
    auth(authorization)
    return PlainTextResponse(_console(_build(f"{a}/{b}/{c}", number)["number"]))


app.mount("/jenkins", jenkins)


# --- Prometheus -----------------------------------------------------------------------------

prometheus = FastAPI()

ALERTS = [
    {"labels": {"alertname": "KubePodCrashLooping", "severity": "warning", "namespace": "shop",
                "app": "checkout-api", "pod": "checkout-api-7d9f8b6c5d-x2k4p"},
     "annotations": {"summary": "Pod shop/checkout-api-7d9f8b6c5d-x2k4p is crash looping"},
     "state": "firing", "activeAt": "2026-12-07T10:03:12Z", "value": "1e+00"},
    {"labels": {"alertname": "CheckoutErrorBudgetBurn", "severity": "critical",
                "namespace": "shop", "app": "checkout-api"},
     "annotations": {"summary": "checkout 5xx ratio 0.97 over 5m (SLO 99.9%)"},
     "state": "firing", "activeAt": "2026-12-07T10:01:40Z", "value": "9.7e-01"},
    {"labels": {"alertname": "DiskWillFillIn4Hours", "severity": "warning",
                "namespace": "billing", "app": "ledger-db"},
     "annotations": {"summary": "ledger-db volume fills in about 4 hours"},
     "state": "pending", "activeAt": "2026-12-07T09:40:00Z", "value": "1e+00"},
]  # fmt: skip


def _prom_ok(data: Any) -> dict[str, Any]:
    return {"status": "success", "data": data}


def _prom_check(query: str) -> None:
    if query.count("(") != query.count(")") or query.count("{") != query.count("}"):
        raise HTTPException(400, detail={"status": "error", "errorType": "bad_data",
                                         "error": "parse error: unclosed bracket"})  # fmt: skip


@prometheus.get("/api/v1/status/buildinfo")
async def prom_buildinfo(authorization: str | None = Header(None)) -> dict[str, Any]:
    auth(authorization)
    return _prom_ok({"version": "2.55.0-fake"})


@prometheus.get("/api/v1/query")
async def prom_query(query: str, authorization: str | None = Header(None)) -> dict[str, Any]:
    auth(authorization)
    _prom_check(query)
    if query == "count(up)":
        return _prom_ok({"resultType": "vector", "result": [{"metric": {}, "value": [0, "12"]}]})
    if "restarts" in query:
        result = [{"metric": {"namespace": "shop", "pod": "checkout-api-7d9f8b6c5d-x2k4p"},
                   "value": [0, "14"]}]  # fmt: skip
    elif "series_flood" in query:
        result = [{"metric": {"i": str(i)}, "value": [0, "1"]} for i in range(45)]
    else:
        result = [{"metric": {"namespace": "shop", "app": "checkout-api"}, "value": [0, "0.97"]}]
    return _prom_ok({"resultType": "vector", "result": result})


@prometheus.get("/api/v1/query_range")
async def prom_range(query: str, start: float, end: float, step: float,
                     authorization: str | None = Header(None)) -> dict[str, Any]:  # fmt: skip
    auth(authorization)
    _prom_check(query)
    if (end - start) / step > 11_000:
        raise HTTPException(400, detail={"status": "error", "errorType": "bad_data",
                                         "error": "exceeded maximum resolution"})  # fmt: skip
    points = []
    t = start
    while t <= end:
        # healthy (0.001) for the first half of the window, then broken (0.97)
        points.append([t, "0.97" if t > (start + end) / 2 else "0.001"])
        t += step
    return _prom_ok(
        {
            "resultType": "matrix",
            "result": [{"metric": {"namespace": "shop", "app": "checkout-api"}, "values": points}],
        }
    )


@prometheus.get("/api/v1/alerts")
async def prom_alerts(authorization: str | None = Header(None)) -> dict[str, Any]:
    auth(authorization)
    return _prom_ok({"alerts": ALERTS})


app.mount("/prometheus", prometheus)


# --- Loki -----------------------------------------------------------------------------------

loki = FastAPI()

LOG_LINES = [
    "INFO starting checkout-api 1.4.2",
    "INFO connecting to postgres://checkout:REDACTED@db:5432/checkout",
    "ERROR config: required variable PAYMENTS_API_URL is not set",
    "WARN payments client disabled; checkout requests will fail with 503",
]


@loki.get("/loki/api/v1/labels")
async def loki_labels(authorization: str | None = Header(None),
                      x_scope_orgid: str | None = Header(None)) -> dict[str, Any]:  # fmt: skip
    auth(authorization)
    return {"status": "success", "data": ["app", "container", "namespace", "pod", "level"]}


@loki.get("/loki/api/v1/query_range")
async def loki_query(query: str, start: int, end: int, limit: int = 100,
                     authorization: str | None = Header(None)) -> dict[str, Any]:  # fmt: skip
    auth(authorization)
    if "{" not in query:
        raise HTTPException(400, "parse error : queries require at least one regexp or equality "
                                 "matcher")  # fmt: skip
    if query.startswith(("count_over_time", "rate", "sum")):
        return {"status": "success", "data": {"resultType": "matrix", "result": [
            {"metric": {"app": "checkout-api"}, "values": [[end / 1e9, "38"]]}]}}  # fmt: skip
    if 'namespace="shop"' not in query and "checkout" not in query:
        return {"status": "success", "data": {"resultType": "streams", "result": []}}
    needle = None
    if '|= "' in query:
        needle = query.split('|= "', 1)[1].split('"', 1)[0]
    values = []
    # 38 restarts' worth of the same four lines, one restart every 30 s, newest first
    for restart in range(38):
        for j, line in enumerate(LOG_LINES):
            ts = end - (restart * 30 + (3 - j)) * 10**9
            if ts >= start and (needle is None or needle in line):
                values.append([str(ts), line])
    values = values[:limit]
    return {"status": "success", "data": {"resultType": "streams", "result": [
        {"stream": {"namespace": "shop", "app": "checkout-api", "container": "checkout-api",
                    "pod": "checkout-api-7d9f8b6c5d-x2k4p"}, "values": values}]}}  # fmt: skip


app.mount("/loki", loki)


# --- Elasticsearch ----------------------------------------------------------------------------

elasticsearch = FastAPI()


@elasticsearch.get("/")
async def es_root(authorization: str | None = Header(None)) -> dict[str, Any]:
    auth(authorization)
    return {"cluster_name": "logs-prod", "version": {"number": "8.15.0"}}


@elasticsearch.post("/{index}/_search")
async def es_search(index: str, request: Request,
                    authorization: str | None = Header(None)) -> dict[str, Any]:  # fmt: skip
    auth(authorization)
    if not index.startswith("logs-"):
        raise HTTPException(404, {"error": {"type": "index_not_found_exception"}})
    body = await request.json()
    must = body["query"]["bool"]["must"][0]["query_string"]["query"]
    level = must.split("level:", 1)[1].split()[0] if "level:" in must else None
    docs = []
    for restart in range(38):
        for j, line in enumerate(LOG_LINES):
            lvl, _, msg = line.partition(" ")
            if level and lvl != level:
                continue
            minute, second = divmod(restart * 30 + (3 - j), 60)
            docs.append({"_index": "logs-shop-2026.12.07", "_source": {
                "@timestamp": f"2026-12-07T10:{59 - minute % 60:02d}:{59 - second:02d}Z",
                "log": {"level": lvl}, "message": msg, "service": {"name": "checkout-api"},
                "kubernetes": {"pod": {"name": "checkout-api-7d9f8b6c5d-x2k4p"}}}})  # fmt: skip
    size = body.get("size", 10)
    return {"hits": {"total": {"value": len(docs), "relation": "eq"}, "hits": docs[:size]}}


app.mount("/elasticsearch", elasticsearch)


# --- Nexus IQ -------------------------------------------------------------------------------

nexus = FastAPI()

IQ_APP = {"id": "4b1d2c3e", "publicId": "checkout-api", "name": "Checkout API"}
IQ_SCAN = "9f8e7d6c5b4a"


def _violation(policy: str, threat: int, reason: str, waived: bool = False) -> dict[str, Any]:
    return {"policyName": policy, "policyThreatLevel": threat, "waived": waived,
            "constraints": [{"constraintName": policy,
                             "conditions": [{"conditionSummary": "Security Vulnerability",
                                             "conditionReason": reason}]}]}  # fmt: skip


IQ_COMPONENTS = [
    {"displayName": "com.fasterxml.jackson.core : jackson-databind : 2.9.10.1",
     "packageUrl": "pkg:maven/com.fasterxml.jackson.core/jackson-databind@2.9.10.1?type=jar",
     "dependencyData": {"directDependency": True},
     "violations": [_violation("Security-High", 8,
                               "Found security vulnerability CVE-2020-36518 with severity 7.5.")]},
    {"displayName": "openssl 1.1.1n-0+deb11u3",
     "packageUrl": "pkg:deb/debian/openssl@1.1.1n-0+deb11u3?arch=amd64",
     "violations": [_violation("Security-Critical", 9,
                               "Found security vulnerability CVE-2023-0286 with severity 7.4.")]},
    {"displayName": "org.apache.logging.log4j : log4j-core : 2.14.1",
     "packageUrl": "pkg:maven/org.apache.logging.log4j/log4j-core@2.14.1?type=jar",
     "dependencyData": {"directDependency": False},
     "violations": [_violation("Security-Critical", 10,
                               "Found security vulnerability CVE-2021-44228 with severity 10.0."),
                    _violation("Security-Critical", 10,
                               "Found security vulnerability CVE-2021-45046 with severity 9.0.")]},
    {"displayName": "left-padder 1.0.0", "packageUrl": "pkg:npm/left-padder@1.0.0",
     "dependencyData": {"directDependency": True},
     "violations": [_violation("Security-High", 7,
                               "Found vulnerability sonatype-2022-4521 with severity 7.1.")]},
    {"displayName": "commons-text 1.9",
     "packageUrl": "pkg:maven/org.apache.commons/commons-text@1.9",
     "violations": [_violation("Security-Medium", 5,
                               "Found security vulnerability CVE-2022-42889 with severity 5.0.")]},
    {"displayName": "netty-codec 4.1.68", "packageUrl": "pkg:maven/io.netty/netty-codec@4.1.68",
     "violations": [_violation("Security-High", 8, "Found CVE-2021-37136.", waived=True)]},
]  # fmt: skip
IQ_FIXES = {
    "pkg:maven/com.fasterxml.jackson.core/jackson-databind": "2.12.6.1",
    "pkg:maven/org.apache.logging.log4j/log4j-core": "2.17.1",
    "pkg:maven/org.apache.commons/commons-text": "1.10.0",
}


@nexus.get("/api/v2/applications")
async def iq_apps(publicId: str | None = None,  # noqa: N803
                  authorization: str | None = Header(None)) -> dict[str, Any]:  # fmt: skip
    auth(authorization)
    apps = [IQ_APP, {"id": "77aa", "publicId": "billing-ledger", "name": "Billing ledger"}]
    return {"applications": [a for a in apps if publicId in (None, a["publicId"])]}


@nexus.get("/api/v2/reports/applications/{app_id}")
async def iq_reports(app_id: str, authorization: str | None = Header(None)) -> list[dict]:
    auth(authorization)
    if app_id != IQ_APP["id"]:
        return []
    return [{"stage": "build", "evaluationDate": "2026-12-07T09:52:40.000+0000",
             "reportHtmlUrl": f"ui/links/application/checkout-api/report/{IQ_SCAN}",
             "reportDataUrl": f"api/v2/applications/checkout-api/reports/{IQ_SCAN}"}]  # fmt: skip


@nexus.get("/api/v2/applications/{public_id}/reports/{scan}/policy")
async def iq_policy(public_id: str, scan: str,
                    authorization: str | None = Header(None)) -> dict[str, Any]:  # fmt: skip
    auth(authorization)
    if (public_id, scan) != ("checkout-api", IQ_SCAN):
        raise HTTPException(404, "report not found")
    return {"application": IQ_APP, "components": IQ_COMPONENTS}


@nexus.post("/api/v2/components/remediation/application/{app_id}")
async def iq_remediation(app_id: str, request: Request, stageId: str = "build",  # noqa: N803
                         authorization: str | None = Header(None)) -> dict[str, Any]:  # fmt: skip
    auth(authorization)
    purl = (await request.json()).get("packageUrl", "")
    base = purl.split("@", 1)[0]
    if base not in IQ_FIXES:
        return {"remediation": {"versionChanges": []}}
    return {"remediation": {"versionChanges": [{"type": "next-no-violations", "data": {
        "component": {"packageUrl": f"{base}@{IQ_FIXES[base]}?type=jar"}}}]}}  # fmt: skip


app.mount("/nexus_iq", nexus)


# --- CloudWatch Logs (the awsJson1.1 protocol boto3 speaks; endpoint_url .../aws) -------------

QUERIES: dict[str, int] = {}
LOG_GROUPS = ["/ecs/shop/checkout-api", "/ecs/shop/cart-api", "/aws/rds/instance/ledger/error"]


@app.post("/aws")
async def aws_json(request: Request) -> Any:
    from fastapi.responses import JSONResponse

    sig = request.headers.get("authorization", "")
    if "Credential=forbidden/" in sig or not sig:
        return JSONResponse({"__type": "UnrecognizedClientException",
                             "message": "The security token included in the request is invalid."},
                            status_code=400)  # fmt: skip
    target = request.headers.get("x-amz-target", "").partition(".")[2]
    body = await request.json()
    if target == "DescribeLogGroups":
        return {"logGroups": [{"logGroupName": g} for g in LOG_GROUPS]}
    if target == "StartQuery":
        missing = [g for g in body["logGroupNames"] if g not in LOG_GROUPS]
        if missing:
            return JSONResponse({"__type": "ResourceNotFoundException",
                                 "message": f"Log group {missing[0]} does not exist"},
                                status_code=400)  # fmt: skip
        qid = f"q-{len(QUERIES) + 1}"
        QUERIES[qid] = 0
        return {"queryId": qid}
    if target == "GetQueryResults":
        QUERIES[body["queryId"]] = polls = QUERIES.get(body["queryId"], 0) + 1
        if polls < 2:
            return {"status": "Running", "results": []}
        rows = [[{"field": "@timestamp", "value": f"2026-12-07 10:{59 - i // 2:02d}:00.000"},
                 {"field": "@message", "value": LOG_LINES[2 if i % 2 == 0 else 1]},
                 {"field": "@ptr", "value": "CmAKJwoj"}] for i in range(6)]  # fmt: skip
        return {"status": "Complete", "results": rows,
                "statistics": {"recordsMatched": 76.0, "recordsScanned": 152.0}}  # fmt: skip
    if target == "StopQuery":
        return {"success": True}
    return JSONResponse({"__type": "UnknownOperationException", "message": target},
                        status_code=400)  # fmt: skip


@app.get("/health")
async def health(_: Request) -> dict[str, str]:
    return {"status": "ok"}
