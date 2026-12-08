"""A stand-in for a Kubernetes API server, read-only, for local dev and tests.

Serves one namespace, `shop`, with a healthy `cart-api` and a crash-looping `checkout-api` whose
last run died on a missing environment variable: just enough for the diagnosis agent's tools.
Any bearer token is accepted, except "forbidden", which gets a 403 like a token without RBAC.

    uvicorn scripts.fake_k8s:app --port 8033
"""

import secrets
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import PlainTextResponse

app = FastAPI(title="fake kubernetes")

NOW = "2026-12-07T10:00:00Z"


def _pod(name: str, app_label: str, *, crashing: bool) -> dict[str, Any]:
    container: dict[str, Any] = {
        "name": app_label,
        "image": f"registry.example/{app_label}:1.4.2",
        "ready": not crashing,
        "restartCount": 14 if crashing else 0,
        "state": {"running": {"startedAt": NOW}},
        "lastState": {},
    }
    if crashing:
        container["state"] = {
            "waiting": {"reason": "CrashLoopBackOff", "message": "back-off 5m0s restarting"}
        }
        container["lastState"] = {
            "terminated": {"reason": "Error", "exitCode": 1, "finishedAt": NOW}
        }
    return {
        "metadata": {"name": name, "namespace": "shop", "labels": {"app": app_label}},
        "spec": {"nodeName": "node-1"},
        "status": {
            "phase": "Running",
            "startTime": "2026-12-07T08:00:00Z",
            "containerStatuses": [container],
        },
    }


PODS = [
    _pod("checkout-api-7d9f8b6c5-x2k4p", "checkout-api", crashing=True),
    _pod("cart-api-5c6d7e8f9-q7w8e", "cart-api", crashing=False),
]

EVENTS = {
    "checkout-api-7d9f8b6c5-x2k4p": [
        {"type": "Normal", "reason": "Pulled", "count": 15, "lastTimestamp": NOW,
         "message": 'Container image "registry.example/checkout-api:1.4.2" already present'},
        {"type": "Warning", "reason": "BackOff", "count": 61, "lastTimestamp": NOW,
         "message": "Back-off restarting failed container checkout-api in pod "
                    "checkout-api-7d9f8b6c5-x2k4p"},
    ],
}  # fmt: skip

# The app logs its database URL with a password in it (random, so nothing secret-shaped sits
# in the repo); the agent must redact it before the model or a person sees it.
LEAKED_PASSWORD = secrets.token_hex(8)

LOGS = {
    ("checkout-api-7d9f8b6c5-x2k4p", True): (
        "2026-12-07T09:59:58Z INFO starting checkout-api 1.4.2\n"
        f"2026-12-07T09:59:58Z INFO connecting to postgres://checkout:{LEAKED_PASSWORD}@db:5432/checkout\n"
        "2026-12-07T09:59:59Z ERROR config: required variable PAYMENTS_API_URL is not set\n"
    ),
    ("checkout-api-7d9f8b6c5-x2k4p", False): "",
    ("cart-api-5c6d7e8f9-q7w8e", False): "2026-12-07T09:00:00Z INFO listening on :8080\n",
}


def _auth(authorization: str | None) -> None:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Unauthorized")
    if authorization.split(" ", 1)[1] == "forbidden":
        raise HTTPException(403, "pods is forbidden")


def _ns(namespace: str) -> None:
    if namespace != "shop":
        raise HTTPException(404, f'namespaces "{namespace}" not found')


@app.get("/version")
async def version(authorization: str | None = Header(None)) -> dict[str, str]:
    _auth(authorization)
    return {"gitVersion": "v1.31.0-fake"}


@app.get("/api/v1/namespaces/{namespace}/pods")
async def pods(
    namespace: str,
    authorization: str | None = Header(None),
    labelSelector: str | None = Query(None),  # noqa: N803 - the API's own name
) -> dict[str, Any]:
    _auth(authorization)
    _ns(namespace)
    items = PODS
    if labelSelector and "=" in labelSelector:
        key, value = labelSelector.split("=", 1)
        items = [p for p in PODS if p["metadata"]["labels"].get(key) == value]
    return {"kind": "PodList", "items": items}


@app.get("/api/v1/namespaces/{namespace}/events")
async def events(
    namespace: str,
    authorization: str | None = Header(None),
    fieldSelector: str = Query(""),  # noqa: N803
) -> dict[str, Any]:
    _auth(authorization)
    _ns(namespace)
    pod = fieldSelector.removeprefix("involvedObject.name=")
    return {"kind": "EventList", "items": EVENTS.get(pod, [])}


@app.get("/api/v1/namespaces/{namespace}/pods/{pod}/log", response_class=PlainTextResponse)
async def logs(
    namespace: str,
    pod: str,
    authorization: str | None = Header(None),
    previous: bool = False,
) -> str:
    _auth(authorization)
    _ns(namespace)
    if (pod, previous) not in LOGS:
        raise HTTPException(404, f'pods "{pod}" not found')
    return LOGS[(pod, previous)]


@app.get("/apis/apps/v1/namespaces/{namespace}/deployments/{name}")
async def deployment(
    namespace: str, name: str, authorization: str | None = Header(None)
) -> dict[str, Any]:
    _auth(authorization)
    _ns(namespace)
    if name not in ("checkout-api", "cart-api"):
        raise HTTPException(404, f'deployments.apps "{name}" not found')
    bad = name == "checkout-api"
    return {
        "metadata": {"name": name, "annotations": {"deployment.kubernetes.io/revision": "7"}},
        "spec": {
            "replicas": 1,
            "template": {"spec": {"containers": [{"image": f"registry.example/{name}:1.4.2"}]}},
        },
        "status": {
            "readyReplicas": 0 if bad else 1,
            "updatedReplicas": 1,
            "availableReplicas": 0 if bad else 1,
            "conditions": [
                {"type": "Available", "status": "False" if bad else "True",
                 "reason": "MinimumReplicasUnavailable" if bad else "MinimumReplicasAvailable",
                 "message": "Deployment does not have minimum availability." if bad else ""},
            ],
        },
    }  # fmt: skip
