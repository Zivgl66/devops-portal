"""Jira Data Center (self-hosted) over REST API v2, authenticated with a personal access token."""

import re
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings

KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]+-\d+$")


class JiraError(Exception):
    pass


@dataclass(frozen=True)
class JiraIssue:
    key: str
    summary: str
    status: str
    status_category: str  # new | indeterminate | done
    assignee: str | None


def normalize_key(raw: str) -> str | None:
    """'ops-12', ' OPS-12 ' or a browse URL -> 'OPS-12'."""
    text = raw.strip().rstrip("/").rsplit("/", 1)[-1].upper()
    return text if KEY_RE.match(text) else None


def _message(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return f"Jira answered HTTP {resp.status_code}"
    parts = list(body.get("errorMessages") or []) + [
        f"{field}: {msg}" for field, msg in (body.get("errors") or {}).items()
    ]
    return "; ".join(parts) or f"Jira answered HTTP {resp.status_code}"


class JiraClient:
    def __init__(self, settings: Settings, http: httpx.AsyncClient | None = None) -> None:
        self.base = settings.jira_base_url.rstrip("/")
        self.browse_base = (settings.jira_browse_url or settings.jira_base_url).rstrip("/")
        self._http = http or httpx.AsyncClient(timeout=20)
        self._headers = {
            "Authorization": f"Bearer {settings.jira_token.get_secret_value()}",
            "Accept": "application/json",
        }

    def browse_url(self, key: str) -> str:
        return f"{self.browse_base}/browse/{key}"

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            return await self._http.request(
                method, f"{self.base}/rest/api/2{path}", headers=self._headers, **kwargs
            )
        except httpx.HTTPError as exc:
            raise JiraError(f"can't reach Jira: {exc}") from exc

    async def create_issue(
        self, *, project: str, issue_type: str, summary: str, description: str
    ) -> str:
        resp = await self._request(
            "POST",
            "/issue",
            json={
                "fields": {
                    "project": {"key": project},
                    "issuetype": {"name": issue_type},
                    "summary": summary[:250],
                    "description": description,
                }
            },
        )
        if resp.status_code not in (200, 201):
            raise JiraError(_message(resp))
        return str(resp.json()["key"])

    async def get_issue(self, key: str) -> JiraIssue | None:
        resp = await self._request(
            "GET", f"/issue/{key}", params={"fields": "summary,status,assignee"}
        )
        if resp.status_code == 404:
            return None
        if resp.status_code != 200:
            raise JiraError(_message(resp))
        body = resp.json()
        fields = body.get("fields") or {}
        status = fields.get("status") or {}
        assignee = fields.get("assignee") or {}
        return JiraIssue(
            key=body["key"],
            summary=fields.get("summary") or "",
            status=status.get("name") or "Unknown",
            status_category=(status.get("statusCategory") or {}).get("key") or "new",
            assignee=assignee.get("displayName"),
        )

    async def aclose(self) -> None:
        await self._http.aclose()


def make_jira(settings: Settings) -> JiraClient | None:
    return JiraClient(settings) if settings.jira_enabled else None
