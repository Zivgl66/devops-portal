"""Department -> team via Microsoft Graph (Entra mode), with Graph faked."""

import httpx
from httpx import ASGITransport, AsyncClient

from app.services.graph import GraphClient, GraphError
from tests.test_entra_auth import CLIENT, TENANT, FakeKeySource, entra_token


def graph_transport(department: str | None = "SRE", user_status: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth2/v2.0/token"):
            return httpx.Response(200, json={"access_token": "g-token", "expires_in": 3600})
        assert request.headers["authorization"] == "Bearer g-token"
        return httpx.Response(user_status, json={"department": department})

    return httpx.MockTransport(handler)


async def test_graph_client_reads_department():
    graph = GraphClient(TENANT, CLIENT, "secret", httpx.AsyncClient(transport=graph_transport()))
    assert await graph.department("oid-1") == "SRE"
    missing = GraphClient(
        TENANT, CLIENT, "s", httpx.AsyncClient(transport=graph_transport(user_status=404))
    )
    assert await missing.department("oid-1") is None
    broken = GraphClient(
        TENANT, CLIENT, "s", httpx.AsyncClient(transport=graph_transport(user_status=500))
    )
    try:
        await broken.department("oid-1")
        raise AssertionError("expected GraphError")
    except GraphError:
        pass


class CountingGraph:
    def __init__(self, department: str | None) -> None:
        self.department_value = department
        self.calls = 0

    async def department(self, oid: str) -> str | None:
        self.calls += 1
        return self.department_value

    async def aclose(self) -> None:
        pass


async def test_entra_user_lands_in_their_department_team(app_factory):
    app = app_factory(auth_mode="entra", entra_tenant_id=TENANT, entra_client_id=CLIENT)
    app.state.entra.key_source = FakeKeySource()
    graph = CountingGraph("SRE")
    app.state.graph = graph
    headers = {"Authorization": f"Bearer {entra_token(roles=None)}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        assert (await c.get("/api/me", headers=headers)).json()["team"] == "SRE"
        await c.get("/api/me", headers=headers)
    assert graph.calls == 1  # re-read at most once a day


async def test_graph_failure_does_not_block_sign_in(app_factory):
    class BrokenGraph(CountingGraph):
        async def department(self, oid: str) -> str | None:
            raise GraphError("boom")

    app = app_factory(auth_mode="entra", entra_tenant_id=TENANT, entra_client_id=CLIENT)
    app.state.entra.key_source = FakeKeySource()
    app.state.graph = BrokenGraph(None)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        resp = await c.get("/api/me", headers={"Authorization": f"Bearer {entra_token()}"})
    assert resp.status_code == 200 and resp.json()["team"] is None
