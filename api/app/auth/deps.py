"""FastAPI dependencies: who is calling, and are they allowed."""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dev import verify_dev_token
from app.auth.principal import AuthError, Principal, Role, principal_from_claims
from app.config import Settings
from app.db import get_session
from app.services.users import sync_user

_bearer = HTTPBearer(auto_error=False)

# The request's database session. scope="function" closes it when the handler returns, before the
# response is sent, so a live stream or a slow download doesn't keep a pooled connection for as
# long as the browser stays connected. Always use this alias: a Depends(get_session) with another
# scope would open a second session in the same request.
SessionDep = Annotated[AsyncSession, Depends(get_session, scope="function")]


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID
    oid: str
    name: str
    email: str | None
    role: Role
    team_id: uuid.UUID | None
    team_name: str | None


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_principal(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> Principal:
    if creds is None:
        raise _unauthorized("missing bearer token")
    settings: Settings = request.app.state.settings
    try:
        if settings.auth_mode == "dev":
            secret = settings.dev_auth_secret.get_secret_value()
            claims = verify_dev_token(creds.credentials, secret)
        else:
            claims = await asyncio.to_thread(request.app.state.entra.verify, creds.credentials)
        return principal_from_claims(claims, settings)
    except AuthError as exc:
        raise _unauthorized(str(exc)) from exc


async def get_current_user(
    request: Request,
    principal: Annotated[Principal, Depends(get_principal)],
    session: SessionDep,
) -> CurrentUser:
    user = await sync_user(session, principal, getattr(request.app.state, "graph", None))
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "account disabled")
    return CurrentUser(
        id=user.id,
        oid=user.entra_oid,
        name=user.display_name,
        email=user.email,
        role=principal.role,  # the token is the source of truth for roles
        team_id=user.team_id,
        team_name=user.team.name if user.team else None,
    )


def require_role(minimum: Role) -> Callable[..., Awaitable[CurrentUser]]:
    async def dependency(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not user.role.at_least(minimum):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"requires {minimum.value} role")
        return user

    return dependency


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]
ContributorDep = Annotated[CurrentUser, Depends(require_role(Role.CONTRIBUTOR))]
AdminDep = Annotated[CurrentUser, Depends(require_role(Role.ADMIN))]
