"""Read-only Kubernetes adapter: pods, events, deployments and container logs.

Talks to the API server's REST endpoints with a bearer token (a ServiceAccount bound to a
read-only ClusterRole that excludes Secrets: see docs/connectors.md), or with the pod's own
ServiceAccount when `in_cluster` is set. Only GET requests exist here.
"""

import json
from pathlib import Path
from typing import Any

import httpx

SA_DIR = Path("/var/run/secrets/kubernetes.io/serviceaccount")


class KubernetesError(Exception):
    pass


class KubernetesClient:
    def __init__(
        self,
        api_url: str,
        token: str,
        *,
        verify: bool | str = True,
        timeout: float = 15,
        log_tail_lines: int = 200,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.log_tail_lines = log_tail_lines
        self._http = httpx.AsyncClient(
            base_url=api_url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}"} if token else {},
            verify=verify,
            timeout=timeout,
            transport=transport,
        )

    @classmethod
    def in_cluster(cls, **kwargs: Any) -> "KubernetesClient":
        token = (SA_DIR / "token").read_text(encoding="utf-8").strip()
        return cls("https://kubernetes.default.svc", token, verify=str(SA_DIR / "ca.crt"), **kwargs)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, params: dict[str, Any] | None = None, *, text: bool = False):
        try:
            resp = await self._http.get(path, params={k: v for k, v in (params or {}).items()
                                                      if v not in (None, "")})  # fmt: skip
        except httpx.HTTPError as exc:
            raise KubernetesError(f"cannot reach the API server: {exc}") from exc
        if resp.status_code == 404:
            raise KubernetesError("not found")
        if resp.status_code in (401, 403):
            raise KubernetesError(f"not allowed ({resp.status_code}): check the token's RBAC")
        if resp.status_code >= 400:
            raise KubernetesError(f"API error {resp.status_code}: {resp.text[:300]}")
        return resp.text if text else resp.json()

    async def version(self) -> str:
        data = await self._get("/version")
        return str(data.get("gitVersion", "?"))

    async def list_pods(self, namespace: str, label_selector: str | None = None) -> list[dict]:
        data = await self._get(f"/api/v1/namespaces/{namespace}/pods",
                               {"labelSelector": label_selector, "limit": 50})  # fmt: skip
        return [_pod(p) for p in data.get("items", [])]

    async def pod_events(self, namespace: str, pod: str) -> list[dict]:
        data = await self._get(
            f"/api/v1/namespaces/{namespace}/events",
            {"fieldSelector": f"involvedObject.name={pod}", "limit": 50},
        )
        events = [
            {
                "type": e.get("type"),
                "reason": e.get("reason"),
                "message": e.get("message"),
                "count": e.get("count"),
                "last_seen": e.get("lastTimestamp") or e.get("eventTime"),
            }
            for e in data.get("items", [])
        ]
        return sorted(events, key=lambda e: str(e["last_seen"] or ""))[-25:]

    async def deployment(self, namespace: str, name: str) -> dict:
        d = await self._get(f"/apis/apps/v1/namespaces/{namespace}/deployments/{name}")
        spec, status = d.get("spec", {}), d.get("status", {})
        containers = spec.get("template", {}).get("spec", {}).get("containers", [])
        return {
            "name": name,
            "replicas": spec.get("replicas"),
            "ready": status.get("readyReplicas", 0),
            "updated": status.get("updatedReplicas", 0),
            "available": status.get("availableReplicas", 0),
            "images": [c.get("image") for c in containers],
            "revision": d.get("metadata", {})
            .get("annotations", {})
            .get("deployment.kubernetes.io/revision"),
            "conditions": [
                {k: c.get(k) for k in ("type", "status", "reason", "message")}
                for c in status.get("conditions", [])
            ],
        }

    async def pod_logs(
        self, namespace: str, pod: str, container: str | None = None, previous: bool = False
    ) -> str:
        return await self._get(
            f"/api/v1/namespaces/{namespace}/pods/{pod}/log",
            {
                "container": container,
                "tailLines": self.log_tail_lines,
                "previous": "true" if previous else None,
            },
            text=True,
        )


def _pod(p: dict) -> dict:
    status = p.get("status", {})
    containers = []
    for c in status.get("containerStatuses", []) or []:
        state = c.get("state", {})
        last = c.get("lastState", {}).get("terminated") or {}
        current = next(iter(state), None)
        containers.append(
            {
                "name": c.get("name"),
                "ready": c.get("ready"),
                "restarts": c.get("restartCount", 0),
                "state": current,
                "reason": (state.get(current) or {}).get("reason") if current else None,
                "last_exit": {k: last.get(k) for k in ("reason", "exitCode", "finishedAt")}
                if last
                else None,
                "image": c.get("image"),
            }
        )
    return {
        "name": p.get("metadata", {}).get("name"),
        "phase": status.get("phase"),
        "node": p.get("spec", {}).get("nodeName"),
        "started": status.get("startTime"),
        "containers": containers,
    }


def as_text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, indent=1, default=str)
