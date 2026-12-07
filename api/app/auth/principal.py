from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from app.config import Settings


class AuthError(Exception):
    """The bearer token is missing, invalid, or not for this API."""


class Role(StrEnum):
    USER = "user"
    CONTRIBUTOR = "contributor"
    ADMIN = "admin"

    @property
    def rank(self) -> int:
        return _RANK[self]

    def at_least(self, other: "Role") -> bool:
        return self.rank >= other.rank


_RANK = {Role.USER: 0, Role.CONTRIBUTOR: 1, Role.ADMIN: 2}


@dataclass(frozen=True)
class Principal:
    """Who is calling, as stated by a verified token."""

    oid: str
    name: str
    email: str | None
    role: Role
    app_roles: frozenset[str] = field(default_factory=frozenset)
    department: str | None = None


def effective_role(app_roles: frozenset[str], settings: Settings) -> Role:
    """Highest portal role among the token's app roles. No matching role means a plain User."""
    if settings.role_admin in app_roles:
        return Role.ADMIN
    if settings.role_contributor in app_roles:
        return Role.CONTRIBUTOR
    return Role.USER


def principal_from_claims(claims: dict[str, Any], settings: Settings) -> Principal:
    oid = claims.get("oid")
    if not oid:
        raise AuthError("token has no oid claim")
    email = claims.get("preferred_username") or claims.get("email") or claims.get("upn")
    roles = claims.get("roles") or []
    if not isinstance(roles, list):
        raise AuthError("roles claim must be a list")
    app_roles = frozenset(str(r) for r in roles)
    return Principal(
        oid=str(oid),
        name=str(claims.get("name") or email or oid),
        email=str(email) if email else None,
        role=effective_role(app_roles, settings),
        app_roles=app_roles,
        department=claims.get("department"),
    )
