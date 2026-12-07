"""Read-only lists for everyone signed in: ticket types and forms, services, categories, users."""

import uuid

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import or_, select

from app.auth.deps import CurrentUserDep, SessionDep
from app.forms import FieldDef, parse_fields
from app.models import ResolutionCategory, Service, TicketType, User
from app.schemas import CategoryRef, TeamRef
from app.services.tickets import current_form

router = APIRouter(prefix="/api", tags=["catalog"])


class TicketTypeOut(BaseModel):
    id: uuid.UUID
    key: str
    name: str
    description: str
    icon: str
    color: str
    form_version: int
    fields: list[FieldDef]


@router.get("/ticket-types")
async def ticket_types(_: CurrentUserDep, session: SessionDep) -> list[TicketTypeOut]:
    types = await session.scalars(
        select(TicketType)
        .where(TicketType.is_active)
        .order_by(TicketType.sort_order, TicketType.name)
    )
    out = []
    for t in types.unique():
        form = await current_form(session, t.id)
        out.append(
            TicketTypeOut(
                id=t.id,
                key=t.key,
                name=t.name,
                description=t.description,
                icon=t.icon,
                color=t.color,
                form_version=form.version,
                fields=parse_fields(form.fields),
            )
        )
    return out


class ServiceOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    owner_team: TeamRef | None


@router.get("/services")
async def services(_: CurrentUserDep, session: SessionDep) -> list[ServiceOut]:
    rows = await session.scalars(select(Service).where(Service.is_active).order_by(Service.name))
    return [
        ServiceOut(
            id=s.id, name=s.name, description=s.description, owner_team=TeamRef.of(s.owner_team)
        )
        for s in rows.unique()
    ]


@router.get("/resolution-categories")
async def resolution_categories(_: CurrentUserDep, session: SessionDep) -> list[CategoryRef]:
    rows = await session.scalars(
        select(ResolutionCategory)
        .where(ResolutionCategory.is_active)
        .order_by(ResolutionCategory.sort_order, ResolutionCategory.name)
    )
    return [CategoryRef(id=c.id, name=c.name) for c in rows]


class UserSearchResult(BaseModel):
    id: uuid.UUID
    name: str
    email: str | None
    team: str | None
    role: str


@router.get("/users")
async def search_users(
    _: CurrentUserDep,
    session: SessionDep,
    q: str = Query("", max_length=100),
    role: str | None = Query(None, pattern="^(team|contributor|admin|user)$"),
    limit: int = Query(20, ge=1, le=50),
) -> list[UserSearchResult]:
    """People pickers: watchers (anyone) and assignees (role=team)."""
    query = select(User).where(User.is_active)
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.where(or_(User.display_name.ilike(like), User.email.ilike(like)))
    if role == "team":
        query = query.where(User.role.in_(("contributor", "admin")))
    elif role:
        query = query.where(User.role == role)
    rows = await session.scalars(query.order_by(User.display_name).limit(limit))
    return [
        UserSearchResult(
            id=u.id,
            name=u.display_name,
            email=u.email,
            team=u.team.name if u.team else None,
            role=u.role,
        )
        for u in rows.unique()
    ]
