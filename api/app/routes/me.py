import uuid

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.auth.deps import CurrentUserDep
from app.auth.principal import Role

router = APIRouter(prefix="/api", tags=["me"])


class Permissions(BaseModel):
    work_tickets: bool
    view_dashboard: bool
    administer: bool


class Features(BaseModel):
    jira: bool
    email: str  # log | smtp | ses
    ticket_prefix: str  # the UI turns "OPS-1042" in text into a link


class Me(BaseModel):
    id: uuid.UUID
    name: str
    email: str | None
    role: Role
    team: str | None
    permissions: Permissions
    features: Features


@router.get("/me")
async def me(user: CurrentUserDep, request: Request) -> Me:
    settings = request.app.state.settings
    return Me(
        id=user.id,
        name=user.name,
        email=user.email,
        role=user.role,
        team=user.team_name,
        permissions=Permissions(
            work_tickets=user.role.at_least(Role.CONTRIBUTOR),
            view_dashboard=user.role.at_least(Role.CONTRIBUTOR),
            administer=user.role.at_least(Role.ADMIN),
        ),
        features=Features(
            jira=settings.jira_enabled,
            email=settings.email_backend,
            ticket_prefix=settings.ticket_prefix,
        ),
    )
