from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.models import User
from tests.conftest import dev_headers


async def test_config_lists_personas(client):
    body = (await client.get("/api/auth/config")).json()
    assert body["mode"] == "dev"
    assert {p["key"] for p in body["dev_personas"]} >= {"admin", "contributor", "user"}
    assert body["client_id"] is None


async def test_admin_persona(client):
    me = (await client.get("/api/me", headers=await dev_headers(client, "admin"))).json()
    assert me["name"] == "Ada Admin"
    assert me["role"] == "admin"
    assert me["team"] == "Platform"
    assert me["permissions"] == {"work_tickets": True, "view_dashboard": True, "administer": True}


async def test_contributor_persona(client):
    me = (await client.get("/api/me", headers=await dev_headers(client, "contributor"))).json()
    assert me["role"] == "contributor"
    assert me["permissions"] == {"work_tickets": True, "view_dashboard": True, "administer": False}


async def test_user_persona(client):
    me = (await client.get("/api/me", headers=await dev_headers(client, "user"))).json()
    assert me["features"]["ticket_prefix"] == "OPS"
    assert me["role"] == "user"
    assert me["team"] == "Payments"
    assert me["permissions"] == {
        "work_tickets": False,
        "view_dashboard": False,
        "administer": False,
    }


async def test_missing_and_bad_tokens_are_401(client):
    assert (await client.get("/api/me")).status_code == 401
    resp = await client.get("/api/me", headers={"Authorization": "Bearer not-a-jwt"})
    assert resp.status_code == 401
    assert resp.headers["www-authenticate"] == "Bearer"


async def test_unknown_persona(client):
    resp = await client.post("/api/auth/dev/login", json={"persona": "mallory"})
    assert resp.status_code == 404


async def test_admin_users_requires_admin(client):
    admin = await dev_headers(client, "admin")
    for persona in ("contributor", "user"):
        resp = await client.get("/api/admin/users", headers=await dev_headers(client, persona))
        assert resp.status_code == 403, persona
    # the two rejected callers still got a user row when they authenticated
    page = (await client.get("/api/admin/users", headers=admin)).json()
    assert page["total"] == 3 and page["page"] == 1 and page["page_size"] == 25
    assert {r["name"] for r in page["items"]} == {"Ada Admin", "Cole Contributor", "Uma User"}
    # search by name, email or team, and page through
    found = (await client.get("/api/admin/users", headers=admin, params={"q": "payments"})).json()
    assert [r["name"] for r in found["items"]] == ["Uma User"]
    small = (await client.get("/api/admin/users", headers=admin,
                              params={"page": 2, "page_size": 2})).json()  # fmt: skip
    assert small["total"] == 3 and len(small["items"]) == 1


async def test_repeat_requests_keep_one_user_row(client, connection):
    headers = await dev_headers(client, "user")
    for _ in range(3):
        assert (await client.get("/api/me", headers=headers)).status_code == 200
    count = await connection.scalar(
        select(func.count()).select_from(User).where(User.entra_oid == "dev-user-payments")
    )
    assert count == 1


async def test_dev_login_disabled_in_entra_mode(app_factory):
    app = app_factory(auth_mode="entra", entra_tenant_id="t", entra_client_id="c")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        resp = await c.post("/api/auth/dev/login", json={"persona": "admin"})
    assert resp.status_code == 404
