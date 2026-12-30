"""Admin-only settings: ticket types and forms, services, categories, teams, users."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, get_args, get_origin

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.infra import ServiceInfra, parse_infra
from app.auth.deps import AdminDep, CurrentUser, SessionDep
from app.forms import FieldDef, FormSchema, parse_fields
from app.models import (
    FormVersion,
    ResolutionCategory,
    Service,
    Team,
    TeamDepartment,
    Ticket,
    TicketType,
    User,
)
from app.schemas import TeamRef, UserRef, model_dump_set
from app.services.tickets import current_form

router = APIRouter(prefix="/api/admin", tags=["admin"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Icon = Literal[
    "alert", "bug", "sparkles", "boxes", "ticket", "shield", "database", "key", "cloud",
    "git", "server", "help", "lock", "rocket",
]  # fmt: skip
Color = Literal["rose", "amber", "sky", "teal", "violet", "slate", "emerald", "orange"]


async def _commit(session: AsyncSession, conflict: str) -> None:
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, conflict) from exc


async def _get(session: AsyncSession, model: type, id_: uuid.UUID, what: str) -> Any:
    row = await session.get(model, id_)
    if row is None:
        raise HTTPException(404, f"{what} not found")
    return row


# --- users & teams -------------------------------------------------------------------------


class UserRow(BaseModel):
    id: uuid.UUID
    name: str
    email: str | None
    role: str
    team: TeamRef | None
    team_locked: bool
    is_active: bool
    last_seen_at: datetime


def _user_row(u: User) -> UserRow:
    return UserRow(
        id=u.id,
        name=u.display_name,
        email=u.email,
        role=u.role,
        team=TeamRef.of(u.team),
        team_locked=u.team_locked,
        is_active=u.is_active,
        last_seen_at=u.last_seen_at,
    )


class UserPage(BaseModel):
    items: list[UserRow]
    total: int
    page: int
    page_size: int


@router.get("/users")
async def list_users(
    _: AdminDep,
    session: SessionDep,
    q: str | None = Query(None, max_length=200),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
) -> UserPage:
    """Everyone who has signed in, most recently seen first; `q` matches name, email or team."""
    query = select(User).outerjoin(Team, Team.id == User.team_id)
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.where(
            or_(User.display_name.ilike(like), User.email.ilike(like), Team.name.ilike(like))
        )
    total = await session.scalar(select(func.count()).select_from(query.subquery())) or 0
    users = await session.scalars(
        query.order_by(User.last_seen_at.desc(), User.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return UserPage(
        items=[_user_row(u) for u in users.unique()],
        total=total,
        page=page,
        page_size=page_size,
    )


class UserUpdate(BaseModel):
    team_id: uuid.UUID | None = None  # set by hand -> locked against directory changes
    team_auto: bool | None = None  # true -> follow the directory again
    is_active: bool | None = None


@router.patch("/users/{user_id}")
async def update_user(
    user_id: uuid.UUID, body: UserUpdate, admin: AdminDep, session: SessionDep
) -> UserRow:
    user: User = await _get(session, User, user_id, "user")
    changes = model_dump_set(body)
    if "team_id" in changes:
        if body.team_id is not None:
            await _get(session, Team, body.team_id, "team")
        user.team_id = body.team_id
        user.team_locked = True
    if body.team_auto:
        user.team_locked = False
        user.department_synced_at = None  # re-read the department at their next request
    if body.is_active is not None:
        if user.id == admin.id and not body.is_active:
            raise HTTPException(422, "you can't deactivate yourself")
        user.is_active = body.is_active
    await session.commit()
    await session.refresh(user)
    return _user_row(user)


class TeamOut(BaseModel):
    id: uuid.UUID
    name: str
    members: int
    departments: list[str]  # in the directory; their people land in this team


class TeamIn(BaseModel):
    name: Name


async def _teams(session: AsyncSession, team_id: uuid.UUID | None = None) -> list[TeamOut]:
    query = select(Team, func.count(User.id)).outerjoin(User, User.team_id == Team.id)
    if team_id is not None:
        query = query.where(Team.id == team_id)
    rows = (await session.execute(query.group_by(Team.id).order_by(Team.name))).all()
    departments: dict[uuid.UUID, list[str]] = {t.id: [] for t, _ in rows}
    for link in await session.scalars(
        select(TeamDepartment)
        .where(TeamDepartment.team_id.in_(departments))
        .order_by(TeamDepartment.department)
    ):
        departments[link.team_id].append(link.department)
    return [TeamOut(id=t.id, name=t.name, members=n, departments=departments[t.id])
            for t, n in rows]  # fmt: skip


@router.get("/teams")
async def list_teams(_: AdminDep, session: SessionDep) -> list[TeamOut]:
    return await _teams(session)


@router.post("/teams", status_code=status.HTTP_201_CREATED)
async def create_team(body: TeamIn, _: AdminDep, session: SessionDep) -> TeamOut:
    team = Team(name=body.name)
    session.add(team)
    await _commit(session, "a team with that name exists")
    return (await _teams(session, team.id))[0]


@router.patch("/teams/{team_id}")
async def rename_team(
    team_id: uuid.UUID, body: TeamIn, _: AdminDep, session: SessionDep
) -> TeamOut:
    team: Team = await _get(session, Team, team_id, "team")
    team.name = body.name
    await _commit(session, "a team with that name exists")
    return (await _teams(session, team.id))[0]


class TeamMerge(BaseModel):
    into: uuid.UUID


@router.post("/teams/{team_id}/merge")
async def merge_team(
    team_id: uuid.UUID, body: TeamMerge, _: AdminDep, session: SessionDep
) -> TeamOut:
    """Move everything a team has (people, tickets, services, departments) to another team and
    delete it."""
    if body.into == team_id:
        raise HTTPException(422, "pick another team to merge into")
    # Locked, so nobody is added to the team while it's emptied; in a fixed order, so merging two
    # teams into each other at the same time can't deadlock.
    rows = await session.scalars(
        select(Team).where(Team.id.in_((team_id, body.into))).order_by(Team.id).with_for_update()
    )
    teams = {t.id: t for t in rows}
    if len(teams) < 2:
        raise HTTPException(404, "team not found")
    source, target = teams[team_id], teams[body.into]
    for column in (
        User.team_id,
        Ticket.team_id,
        Service.owner_team_id,
        TeamDepartment.team_id,
    ):
        await session.execute(
            update(column.class_).where(column == source.id).values({column: target.id})
        )
    await session.delete(source)
    await session.commit()
    return (await _teams(session, target.id))[0]


# --- services ------------------------------------------------------------------------------


class ServiceAdminOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    owner_team: TeamRef | None
    is_active: bool
    infra: ServiceInfra


class ServiceIn(BaseModel):
    name: Name
    description: str = Field("", max_length=2_000)
    owner_team_id: uuid.UUID | None = None
    infra: ServiceInfra = Field(default_factory=ServiceInfra)


class ServiceUpdate(BaseModel):
    name: Name | None = None
    description: str | None = Field(None, max_length=2_000)
    owner_team_id: uuid.UUID | None = None
    is_active: bool | None = None
    infra: ServiceInfra | None = None


def _service_out(s: Service) -> ServiceAdminOut:
    return ServiceAdminOut(
        id=s.id,
        name=s.name,
        description=s.description,
        owner_team=TeamRef.of(s.owner_team),
        is_active=s.is_active,
        infra=parse_infra(s.infra),
    )


class InfraField(BaseModel):
    key: str
    label: str
    required: bool
    array: bool
    help: str


@router.get("/services/infra-fields")
async def infra_fields(_: AdminDep) -> dict[str, list[InfraField]]:
    """The "Where it runs" form: one section per connector type, its fields (all text)."""
    out: dict[str, list[InfraField]] = {}
    for kind, field in ServiceInfra.model_fields.items():
        model = next(a for a in get_args(field.annotation) if a is not type(None))
        out[kind] = [
            InfraField(
                key=key,
                label=key.replace("_", " ").capitalize(),
                required=f.is_required(),
                array=get_origin(f.annotation) is list,
                help=f.description or "",
            )
            for key, f in model.model_fields.items()
        ]
    return out


@router.get("/services")
async def list_services(_: AdminDep, session: SessionDep) -> list[ServiceAdminOut]:
    rows = await session.scalars(select(Service).order_by(Service.name))
    return [_service_out(s) for s in rows.unique()]


@router.post("/services", status_code=status.HTTP_201_CREATED)
async def create_service(body: ServiceIn, _: AdminDep, session: SessionDep) -> ServiceAdminOut:
    if body.owner_team_id:
        await _get(session, Team, body.owner_team_id, "team")
    service = Service(
        name=body.name,
        description=body.description,
        owner_team_id=body.owner_team_id,
        infra=body.infra.model_dump(exclude_none=True),
    )
    session.add(service)
    await _commit(session, "a service with that name exists")
    await session.refresh(service)
    return _service_out(service)


@router.patch("/services/{service_id}")
async def update_service(
    service_id: uuid.UUID, body: ServiceUpdate, _: AdminDep, session: SessionDep
) -> ServiceAdminOut:
    service: Service = await _get(session, Service, service_id, "service")
    changes = model_dump_set(body)
    if changes.get("owner_team_id"):
        await _get(session, Team, changes["owner_team_id"], "team")
    if body.infra is not None:
        changes["infra"] = body.infra.model_dump(exclude_none=True)
    for key, value in changes.items():
        if value is None and key != "owner_team_id":
            continue
        setattr(service, key, value)
    await _commit(session, "a service with that name exists")
    await session.refresh(service)
    return _service_out(service)


# --- resolution categories -------------------------------------------------------------------


class CategoryOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    is_active: bool
    sort_order: int


class CategoryIn(BaseModel):
    name: Name
    description: str = Field("", max_length=1_000)
    sort_order: int = 0


class CategoryUpdate(BaseModel):
    name: Name | None = None
    description: str | None = Field(None, max_length=1_000)
    is_active: bool | None = None
    sort_order: int | None = None


def _category_out(c: ResolutionCategory) -> CategoryOut:
    return CategoryOut(
        id=c.id,
        name=c.name,
        description=c.description,
        is_active=c.is_active,
        sort_order=c.sort_order,
    )


@router.get("/resolution-categories")
async def list_categories(_: AdminDep, session: SessionDep) -> list[CategoryOut]:
    rows = await session.scalars(
        select(ResolutionCategory).order_by(ResolutionCategory.sort_order, ResolutionCategory.name)
    )
    return [_category_out(c) for c in rows]


@router.post("/resolution-categories", status_code=status.HTTP_201_CREATED)
async def create_category(body: CategoryIn, _: AdminDep, session: SessionDep) -> CategoryOut:
    category = ResolutionCategory(**body.model_dump())
    session.add(category)
    await _commit(session, "a category with that name exists")
    return _category_out(category)


@router.patch("/resolution-categories/{category_id}")
async def update_category(
    category_id: uuid.UUID, body: CategoryUpdate, _: AdminDep, session: SessionDep
) -> CategoryOut:
    category: ResolutionCategory = await _get(session, ResolutionCategory, category_id, "category")
    for key, value in model_dump_set(body).items():
        if value is not None:
            setattr(category, key, value)
    await _commit(session, "a category with that name exists")
    return _category_out(category)


# --- ticket types & forms ---------------------------------------------------------------------


class FormVersionInfo(BaseModel):
    version: int
    created_at: datetime
    created_by: UserRef | None
    field_count: int


class TicketTypeAdmin(BaseModel):
    id: uuid.UUID
    key: str
    name: str
    description: str
    icon: str
    color: str
    is_active: bool
    sort_order: int
    default_assignee: UserRef | None
    jira_project_key: str | None
    jira_issue_type: str | None
    agent_auto_run: bool
    form_version: int
    fields: list[FieldDef]
    ticket_count: int
    versions: list[FormVersionInfo] = []


async def _type_admin(
    session: AsyncSession, t: TicketType, with_versions: bool = False
) -> TicketTypeAdmin:
    form = await current_form(session, t.id)
    count = await session.scalar(select(func.count(Ticket.id)).where(Ticket.ticket_type_id == t.id))
    versions: list[FormVersionInfo] = []
    if with_versions:
        rows = await session.execute(
            select(FormVersion, User)
            .outerjoin(User, User.id == FormVersion.created_by_id)
            .where(FormVersion.ticket_type_id == t.id)
            .order_by(FormVersion.version.desc())
        )
        versions = [
            FormVersionInfo(
                version=fv.version,
                created_at=fv.created_at,
                created_by=UserRef.of(u),
                field_count=len(fv.fields),
            )
            for fv, u in rows.unique().all()
        ]
    return TicketTypeAdmin(
        id=t.id,
        key=t.key,
        name=t.name,
        description=t.description,
        icon=t.icon,
        color=t.color,
        is_active=t.is_active,
        sort_order=t.sort_order,
        default_assignee=UserRef.of(t.default_assignee),
        jira_project_key=t.jira_project_key,
        jira_issue_type=t.jira_issue_type,
        agent_auto_run=t.agent_auto_run,
        form_version=form.version,
        fields=parse_fields(form.fields),
        ticket_count=count or 0,
        versions=versions,
    )


@router.get("/ticket-types")
async def list_types(_: AdminDep, session: SessionDep) -> list[TicketTypeAdmin]:
    rows = await session.scalars(
        select(TicketType).order_by(TicketType.sort_order, TicketType.name)
    )
    return [await _type_admin(session, t) for t in rows.unique().all()]


@router.get("/ticket-types/{type_id}")
async def get_type(type_id: uuid.UUID, _: AdminDep, session: SessionDep) -> TicketTypeAdmin:
    t: TicketType = await _get(session, TicketType, type_id, "ticket type")
    return await _type_admin(session, t, with_versions=True)


class TicketTypeIn(BaseModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9-]{1,39}$")
    name: Name
    description: str = Field("", max_length=500)
    icon: Icon = "ticket"
    color: Color = "slate"
    form: FormSchema


class TicketTypeUpdate(BaseModel):
    name: Name | None = None
    description: str | None = Field(None, max_length=500)
    icon: Icon | None = None
    color: Color | None = None
    is_active: bool | None = None
    sort_order: int | None = None
    default_assignee_id: uuid.UUID | None = None
    jira_project_key: str | None = Field(None, max_length=40)
    jira_issue_type: str | None = Field(None, max_length=80)
    agent_auto_run: bool | None = None


NULLABLE = {"default_assignee_id", "jira_project_key", "jira_issue_type"}


async def _check_assignee(session: AsyncSession, user_id: uuid.UUID) -> None:
    user = await session.get(User, user_id)
    if user is None or not user.is_active or user.role not in ("contributor", "admin"):
        raise HTTPException(422, "the default assignee must be on the DevOps team")


@router.post("/ticket-types", status_code=status.HTTP_201_CREATED)
async def create_type(body: TicketTypeIn, admin: AdminDep, session: SessionDep) -> TicketTypeAdmin:
    last = await session.scalar(select(func.max(TicketType.sort_order)))
    t = TicketType(
        key=body.key,
        name=body.name,
        description=body.description,
        icon=body.icon,
        color=body.color,
        sort_order=(last or 0) + 1,
    )
    session.add(t)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(409, "a ticket type with that key exists") from exc
    session.add(_form_row(t.id, 1, body.form, admin))
    await session.commit()
    await session.refresh(t)
    return await _type_admin(session, t, with_versions=True)


def _serialize(fields: list[FieldDef]) -> list[dict[str, Any]]:
    return [f.model_dump(exclude_none=True) for f in fields]


def _form_row(
    type_id: uuid.UUID, version: int, form: FormSchema, admin: CurrentUser
) -> FormVersion:
    return FormVersion(
        ticket_type_id=type_id,
        version=version,
        fields=_serialize(form.fields),
        created_by_id=admin.id,
    )


@router.patch("/ticket-types/{type_id}")
async def update_type(
    type_id: uuid.UUID, body: TicketTypeUpdate, _: AdminDep, session: SessionDep
) -> TicketTypeAdmin:
    t: TicketType = await _get(session, TicketType, type_id, "ticket type")
    changes = model_dump_set(body)
    if changes.get("default_assignee_id"):
        await _check_assignee(session, changes["default_assignee_id"])
    for key in ("jira_project_key", "jira_issue_type"):
        if isinstance(changes.get(key), str):
            changes[key] = changes[key].strip() or None
    for key, value in changes.items():
        if value is None and key not in NULLABLE:
            continue
        setattr(t, key, value)
    await session.commit()
    t = await session.scalar(
        select(TicketType).where(TicketType.id == type_id).execution_options(populate_existing=True)
    )
    assert t is not None
    return await _type_admin(session, t, with_versions=True)


@router.put("/ticket-types/{type_id}/form")
async def save_form(
    type_id: uuid.UUID, form: FormSchema, admin: AdminDep, session: SessionDep
) -> TicketTypeAdmin:
    """Publish a new form version. Existing tickets keep the version they were filed with."""
    t: TicketType = await _get(session, TicketType, type_id, "ticket type")
    current = await current_form(session, t.id)
    if _serialize(form.fields) != _serialize(parse_fields(current.fields)):  # only real changes
        session.add(_form_row(t.id, current.version + 1, form, admin))
        await session.commit()
    return await _type_admin(session, t, with_versions=True)
