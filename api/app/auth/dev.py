"""Development-only sign-in: pick a persona, get a locally signed token.

Enabled only when PORTAL_AUTH_MODE=dev, which Settings refuses in production.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from app.auth.principal import AuthError

DEV_ISSUER = "devops-portal-dev"
DEV_AUDIENCE = "devops-portal"
DEV_TOKEN_TTL = timedelta(hours=12)

DEV_PERSONAS: list[dict[str, Any]] = [
    {
        "key": "admin",
        "oid": "dev-admin",
        "name": "Ada Admin",
        "email": "ada.admin@example.dev",
        "roles": ["Admin"],
        "department": "Platform",
    },
    {
        "key": "contributor",
        "oid": "dev-contributor",
        "name": "Cole Contributor",
        "email": "cole.contributor@example.dev",
        "roles": ["Contributor"],
        "department": "DevOps",
    },
    {
        "key": "user",
        "oid": "dev-user-payments",
        "name": "Uma User",
        "email": "uma.user@example.dev",
        "roles": [],
        "department": "Payments",
    },
    {
        "key": "user2",
        "oid": "dev-user-data",
        "name": "Dan Data",
        "email": "dan.data@example.dev",
        "roles": [],
        "department": "Data",
    },
]


def find_persona(key: str) -> dict[str, Any] | None:
    return next((p for p in DEV_PERSONAS if p["key"] == key), None)


def issue_dev_token(persona: dict[str, Any], secret: str) -> str:
    now = datetime.now(UTC)
    claims = {
        "iss": DEV_ISSUER,
        "aud": DEV_AUDIENCE,
        "iat": now,
        "exp": now + DEV_TOKEN_TTL,
        "oid": persona["oid"],
        "name": persona["name"],
        "preferred_username": persona["email"],
        "roles": persona["roles"],
        "department": persona["department"],
    }
    return jwt.encode(claims, secret, algorithm="HS256")


def verify_dev_token(token: str, secret: str) -> dict[str, Any]:
    try:
        return jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            audience=DEV_AUDIENCE,
            issuer=DEV_ISSUER,
            options={"require": ["exp", "iat", "oid"]},
        )
    except jwt.PyJWTError as exc:
        raise AuthError(f"invalid dev token: {exc}") from exc
