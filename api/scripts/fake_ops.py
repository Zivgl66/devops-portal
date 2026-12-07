"""Stand-ins for the systems the diagnosis agent reads (and, with approval, writes to).

One app, one path prefix per system, all telling the same story as scripts/fake_k8s.py: the
`checkout-api` service crash-loops since revision a1b2c3d (09:58), which dropped the
PAYMENTS_API_URL setting; its image also carries a vulnerable library that Nexus IQ flags.

    uvicorn scripts.fake_ops:app --port 8034

    /argocd     Argo CD API (applications)
    /jenkins    Jenkins (job shop/checkout-api/main: #41 ok, #42 UNSTABLE on Nexus IQ, deployed)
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
async def jenkins_console(a: str, b: str, c: str, number: str,
                          authorization: str | None = Header(None)) -> PlainTextResponse:  # fmt: skip
    auth(authorization)
    return PlainTextResponse(_console(_build(f"{a}/{b}/{c}", number)["number"]))


app.mount("/jenkins", jenkins)


@app.get("/health")
async def health(_: Request) -> dict[str, str]:
    return {"status": "ok"}
