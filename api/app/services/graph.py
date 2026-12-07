"""Microsoft Graph: read a user's department (their portal team) with the app's own identity."""

import logging
import time

import httpx

log = logging.getLogger(__name__)


class GraphError(Exception):
    pass


class GraphClient:
    """Client-credentials access to Graph. Needs User.Read.All (application) with admin consent."""

    def __init__(
        self,
        tenant_id: str,
        client_id: str,
        client_secret: str,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self._token_url = f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token"
        self._client_id = client_id
        self._client_secret = client_secret
        self._http = http or httpx.AsyncClient(timeout=10)
        self._token: str | None = None
        self._token_expires = 0.0

    async def _access_token(self) -> str:
        if self._token and time.monotonic() < self._token_expires - 60:
            return self._token
        resp = await self._http.post(
            self._token_url,
            data={
                "grant_type": "client_credentials",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "scope": "https://graph.microsoft.com/.default",
            },
        )
        if resp.status_code != 200:
            raise GraphError(f"token request failed: HTTP {resp.status_code}")
        body = resp.json()
        self._token = body["access_token"]
        self._token_expires = time.monotonic() + int(body.get("expires_in", 3600))
        return self._token

    async def department(self, oid: str) -> str | None:
        """The user's department, or None when it's empty or the user isn't found."""
        try:
            token = await self._access_token()
            resp = await self._http.get(
                f"https://graph.microsoft.com/v1.0/users/{oid}",
                params={"$select": "department"},
                headers={"Authorization": f"Bearer {token}"},
            )
        except httpx.HTTPError as exc:
            raise GraphError(str(exc)) from exc
        if resp.status_code == 404:
            return None
        if resp.status_code != 200:
            raise GraphError(f"user lookup failed: HTTP {resp.status_code}")
        department = resp.json().get("department")
        return department.strip() if isinstance(department, str) and department.strip() else None

    async def aclose(self) -> None:
        await self._http.aclose()
