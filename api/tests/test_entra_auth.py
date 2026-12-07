"""Entra token validation, with a locally generated signing key standing in for Entra's JWKS."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport, AsyncClient

TENANT = "11111111-1111-1111-1111-111111111111"
CLIENT = "22222222-2222-2222-2222-222222222222"
ENTRA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ROGUE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@dataclass
class _SigningKey:
    key: Any


class FakeKeySource:
    """Plays the tenant JWKS: always returns Entra's public key."""

    def get_signing_key_from_jwt(self, token: str) -> _SigningKey:
        return _SigningKey(ENTRA_KEY.public_key())


def entra_token(key=ENTRA_KEY, **overrides: Any) -> str:
    now = datetime.now(UTC)
    claims: dict[str, Any] = {
        "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0",
        "aud": CLIENT,
        "tid": TENANT,
        "oid": "aaaaaaaa-0000-0000-0000-000000000001",
        "name": "Erin Entra",
        "preferred_username": "erin@corp.example",
        "roles": ["Contributor"],
        "scp": "access_as_user",
        "iat": now,
        "exp": now + timedelta(hours=1),
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "test"})


@pytest.fixture
async def entra_client(app_factory):
    app = app_factory(auth_mode="entra", entra_tenant_id=TENANT, entra_client_id=CLIENT)
    app.state.entra.key_source = FakeKeySource()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def get_me(client: AsyncClient, token: str):
    return await client.get("/api/me", headers={"Authorization": f"Bearer {token}"})


async def test_config_exposes_entra_settings(entra_client):
    body = (await entra_client.get("/api/auth/config")).json()
    assert body == {
        "mode": "entra",
        "tenant_id": TENANT,
        "client_id": CLIENT,
        "api_scope": f"api://{CLIENT}/access_as_user",
        "dev_personas": [],
    }


async def test_valid_contributor_token(entra_client):
    resp = await get_me(entra_client, entra_token())
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "Erin Entra"
    assert body["email"] == "erin@corp.example"
    assert body["role"] == "contributor"


async def test_admin_role_wins_over_contributor(entra_client):
    resp = await get_me(entra_client, entra_token(roles=["Contributor", "Admin"]))
    assert resp.json()["role"] == "admin"


async def test_no_roles_means_user(entra_client):
    resp = await get_me(entra_client, entra_token(roles=None))
    assert resp.json()["role"] == "user"


async def test_v1_token_accepted(entra_client):
    token = entra_token(iss=f"https://sts.windows.net/{TENANT}/", aud=f"api://{CLIENT}")
    assert (await get_me(entra_client, token)).status_code == 200


async def test_role_change_applies_on_next_token(entra_client):
    await get_me(entra_client, entra_token(roles=["Admin"]))
    resp = await get_me(entra_client, entra_token(roles=[]))
    assert resp.json()["role"] == "user"


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"aud": "33333333-3333-3333-3333-333333333333"}, id="wrong-audience"),
        pytest.param({"tid": "other-tenant"}, id="wrong-tenant"),
        pytest.param({"iss": "https://login.microsoftonline.com/other/v2.0"}, id="wrong-issuer"),
        pytest.param({"scp": "User.Read"}, id="missing-scope"),
        pytest.param({"scp": None}, id="app-only-token"),
        pytest.param({"oid": None}, id="no-oid"),
        pytest.param(
            {"exp": datetime.now(UTC) - timedelta(hours=1), "iat": datetime.now(UTC)},
            id="expired",
        ),
    ],
)
async def test_rejected_tokens(entra_client, overrides):
    resp = await get_me(entra_client, entra_token(**overrides))
    assert resp.status_code == 401


async def test_token_signed_by_another_key_rejected(entra_client):
    resp = await get_me(entra_client, entra_token(key=ROGUE_KEY))
    assert resp.status_code == 401
