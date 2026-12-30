import logging
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import PurePath
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import Select, false, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import CurrentUser, CurrentUserDep, SessionDep
from app.config import Settings
from app.forms import FieldDef, parse_fields
from app.models import Attachment, Comment, FormVersion, Ticket, TicketEvent, TicketType, Watcher
from app.schemas import (
    CategoryRef,
    Priority,
    ServiceRef,
    Status,
    TeamRef,
    TicketTypeRef,
    UserRef,
    model_dump_set,
)
from app.services import jira_tickets
from app.services import sla as sla_svc
from app.services import tickets as svc
from app.services.jira import JiraClient
from app.storage import ALLOWED_TYPES, INLINE_TYPES, Storage

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["tickets"])


def _raise(exc: svc.TicketError) -> HTTPException:
    detail: Any = {"message": exc.message, **exc.extra} if exc.extra else exc.message
    return HTTPException(exc.status_code, detail)


def _settings(request: Request) -> Settings:
    return request.app.state.settings


async def _load(session: AsyncSession, number: int, user: CurrentUser) -> Ticket:
    try:
        return await svc.get_visible_ticket(session, number, user)
    except svc.TicketError as exc:
        raise _raise(exc) from exc


async def _reload(session: AsyncSession, ticket_id: uuid.UUID) -> Ticket:
    ticket = await session.scalar(
        select(Ticket).where(Ticket.id == ticket_id).execution_options(populate_existing=True)
    )
    assert ticket is not None
    return ticket


# --- models ------------------------------------------------------------------------------


class ClockOut(BaseModel):
    state: Literal["ok", "warning", "breached", "paused", "met", "missed", "stopped"]
    due_at: datetime | None
    warn_at: datetime | None


class SlaBadge(ClockOut):
    clock: Literal["response", "resolution"]


class TicketSummary(BaseModel):
    id: uuid.UUID
    key: str
    number: int
    title: str
    status: Status
    priority: Priority
    type: TicketTypeRef
    requester: UserRef
    assignee: UserRef | None
    team: TeamRef | None
    service: ServiceRef | None
    created_at: datetime
    updated_at: datetime
    sla: SlaBadge | None = None


def _clock(c: sla_svc.Clock | None) -> ClockOut | None:
    return ClockOut(state=c.state, due_at=c.due_at, warn_at=c.warn_at) if c else None


def summary(ticket: Ticket, prefix: str) -> TicketSummary:
    return TicketSummary(
        id=ticket.id,
        key=svc.ticket_key(prefix, ticket.number),
        number=ticket.number,
        title=ticket.title,
        status=ticket.status,  # type: ignore[arg-type]
        priority=ticket.priority,  # type: ignore[arg-type]
        type=TicketTypeRef.of(ticket.ticket_type),
        requester=UserRef.of(ticket.requester),  # type: ignore[arg-type]
        assignee=UserRef.of(ticket.assignee),
        team=TeamRef.of(ticket.team),
        service=ServiceRef.of(ticket.service),
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
        sla=_badge(ticket),
    )


def _badge(ticket: Ticket) -> SlaBadge | None:
    head = sla_svc.headline(ticket, datetime.now(UTC))
    if head is None:
        return None
    which, c = head
    return SlaBadge(clock=which, state=c.state, due_at=c.due_at, warn_at=c.warn_at)  # type: ignore[arg-type]


class TicketPage(BaseModel):
    items: list[TicketSummary]
    total: int
    page: int
    page_size: int


class Resolution(BaseModel):
    category: CategoryRef | None
    notes: str | None
    root_cause: str | None  # only for the DevOps team


class AttachmentOut(BaseModel):
    id: uuid.UUID
    filename: str
    content_type: str
    size: int
    uploaded_by: UserRef | None
    created_at: datetime
    can_remove: bool


class ActivityItem(BaseModel):
    kind: Literal["comment", "event"]
    id: str
    created_at: datetime
    internal: bool
    actor: UserRef | None
    body: str | None = None  # comments
    type: str | None = None  # events
    data: dict[str, Any] | None = None
    can_remove: bool = False  # comments


class TicketPermissions(BaseModel):
    transitions: list[Status]
    is_team: bool
    is_requester: bool
    can_assign_anyone: bool
    can_take: bool
    can_release: bool
    can_manage_watchers: bool
    is_watching: bool


class SlaOut(BaseModel):
    response: ClockOut | None
    resolution: ClockOut | None
    paused: bool


class JiraLink(BaseModel):
    key: str
    url: str
    status: str | None
    status_category: str | None
    assignee: str | None
    synced_at: datetime | None


class JiraDefaults(BaseModel):
    project: str
    issue_type: str


class TicketDetail(TicketSummary):
    description: str
    fields: dict[str, Any]
    form: list[FieldDef]
    form_version: int
    resolution: Resolution | None
    duplicate_of: str | None
    first_response_at: datetime | None
    resolved_at: datetime | None
    closed_at: datetime | None
    watchers: list[UserRef]
    attachments: list[AttachmentOut]
    activity: list[ActivityItem]
    permissions: TicketPermissions
    sla_detail: SlaOut
    jira: JiraLink | None  # DevOps team only
    jira_defaults: JiraDefaults | None  # DevOps team only, when Jira is configured


async def detail(
    request: Request, session: AsyncSession, ticket: Ticket, user: CurrentUser
) -> TicketDetail:
    settings: Settings = request.app.state.settings
    prefix = settings.ticket_prefix
    jira: JiraClient | None = request.app.state.jira
    team = svc.is_team(user)
    form = await session.get(FormVersion, ticket.form_version_id)
    assert form is not None
    watchers = (await session.scalars(select(Watcher).where(Watcher.ticket_id == ticket.id))).all()
    attachments = (
        await session.scalars(
            select(Attachment)
            .where(Attachment.ticket_id == ticket.id)
            .order_by(Attachment.created_at)
        )
    ).all()

    comment_q = select(Comment).where(Comment.ticket_id == ticket.id)
    event_q = select(TicketEvent).where(TicketEvent.ticket_id == ticket.id)
    if not team:
        comment_q = comment_q.where(Comment.internal.is_(False))
        event_q = event_q.where(TicketEvent.internal.is_(False))
    activity = [
        ActivityItem(
            kind="comment",
            id=str(c.id),
            created_at=c.created_at,
            internal=c.internal,
            actor=UserRef.of(c.author),
            body=c.body,
            can_remove=svc.can_remove(user, c.author_id),
        )
        for c in (await session.scalars(comment_q)).all()
    ] + [
        ActivityItem(
            kind="event",
            id=str(e.id),
            created_at=e.created_at,
            internal=e.internal,
            actor=UserRef.of(e.actor),
            type=e.type,
            data=e.data,
        )
        for e in (await session.scalars(event_q)).all()
    ]
    # time, then events before comments (a status change that carries a comment), then event id
    activity.sort(
        key=lambda a: (a.created_at, a.kind == "comment", int(a.id) if a.kind == "event" else 0)
    )

    duplicate_of = None
    if ticket.duplicate_of_id:
        number = await session.scalar(
            select(Ticket.number).where(Ticket.id == ticket.duplicate_of_id)
        )
        duplicate_of = svc.ticket_key(prefix, number) if number else None

    resolution = None
    if ticket.resolution_category_id or ticket.resolution_notes:
        resolution = Resolution(
            category=CategoryRef.of(ticket.resolution_category),
            notes=ticket.resolution_notes,
            root_cause=ticket.root_cause if team else None,
        )

    is_requester = ticket.requester_id == user.id
    now = datetime.now(UTC)
    jira_link = None
    if team and ticket.jira_key:
        jira_link = JiraLink(
            key=ticket.jira_key,
            url=jira.browse_url(ticket.jira_key) if jira else "",
            status=ticket.jira_status,
            status_category=ticket.jira_status_category,
            assignee=ticket.jira_assignee,
            synced_at=ticket.jira_synced_at,
        )
    jira_defaults = None
    if team and jira is not None:
        jira_defaults = JiraDefaults(
            project=ticket.ticket_type.jira_project_key or settings.jira_default_project,
            issue_type=ticket.ticket_type.jira_issue_type or settings.jira_default_issue_type,
        )
    return TicketDetail(
        **summary(ticket, prefix).model_dump(),
        description=ticket.description,
        fields=ticket.fields,
        form=parse_fields(form.fields),
        form_version=form.version,
        resolution=resolution,
        duplicate_of=duplicate_of,
        first_response_at=ticket.first_response_at,
        resolved_at=ticket.resolved_at,
        closed_at=ticket.closed_at,
        watchers=[UserRef.of(w.user) for w in watchers],  # type: ignore[misc]
        attachments=[
            AttachmentOut(
                id=a.id,
                filename=a.filename,
                content_type=a.content_type,
                size=a.size,
                uploaded_by=UserRef.of(a.uploaded_by),
                created_at=a.created_at,
                can_remove=svc.can_remove(user, a.uploaded_by_id),
            )
            for a in attachments
        ],
        activity=activity,
        permissions=TicketPermissions(
            transitions=svc.allowed_transitions(ticket, user),  # type: ignore[arg-type]
            is_team=team,
            is_requester=is_requester,
            can_assign_anyone=user.role.value == "admin",
            can_take=team and ticket.assignee_id != user.id,
            can_release=team and ticket.assignee_id == user.id,
            can_manage_watchers=team or is_requester,
            is_watching=any(w.user_id == user.id for w in watchers),
        ),
        sla_detail=SlaOut(
            response=_clock(sla_svc.clock(ticket, "response", now)),
            resolution=_clock(sla_svc.clock(ticket, "resolution", now)),
            paused=ticket.sla_paused_at is not None,
        ),
        jira=jira_link,
        jira_defaults=jira_defaults,
    )


# --- list / search -------------------------------------------------------------------------


Scope = Literal["all", "mine", "team", "watching", "assigned", "unassigned"]
SORTS = {
    "updated": (Ticket.updated_at.desc(),),
    "created": (Ticket.created_at.desc(),),
    "priority": (Ticket.priority.asc(), Ticket.updated_at.desc()),
}


def _filtered(
    user: CurrentUser,
    scope: Scope,
    status_: str | None,
    type_: str | None,
    priority: str | None,
    service_id: uuid.UUID | None,
    assignee_id: uuid.UUID | None,
    q: str | None,
) -> Select[tuple[Ticket]]:
    query = select(Ticket).where(svc.visibility_clause(user))
    match scope:
        case "mine":
            query = query.where(Ticket.requester_id == user.id)
        case "team":
            query = (
                query.where(Ticket.team_id == user.team_id)
                if user.team_id
                else query.where(false())
            )
        case "watching":
            query = query.where(
                Ticket.id.in_(select(Watcher.ticket_id).where(Watcher.user_id == user.id))
            )
        case "assigned":
            query = query.where(Ticket.assignee_id == user.id)
        case "unassigned":
            query = query.where(Ticket.assignee_id.is_(None))
    if status_ == "open":
        query = query.where(Ticket.status.in_(svc.OPEN_STATUSES))
    elif status_ == "done":
        query = query.where(Ticket.status.in_(svc.DONE_STATUSES))
    elif status_:
        query = query.where(Ticket.status == status_)
    if type_:
        query = query.where(Ticket.ticket_type.has(TicketType.key == type_))
    if priority:
        query = query.where(Ticket.priority == priority)
    if service_id:
        query = query.where(Ticket.service_id == service_id)
    if assignee_id:
        query = query.where(Ticket.assignee_id == assignee_id)
    if q and q.strip():
        number = svc.parse_ticket_ref(q.strip())
        if number is not None:
            query = query.where(Ticket.number == number)
        else:
            query = query.where(Ticket.search.op("@@")(func.websearch_to_tsquery("english", q)))
    return query


@router.get("/tickets")
async def list_tickets(
    request: Request,
    user: CurrentUserDep,
    session: SessionDep,
    scope: Scope = "all",
    status_: str | None = Query(None, alias="status"),
    type_: str | None = Query(None, alias="type"),
    priority: Priority | None = None,
    service_id: uuid.UUID | None = None,
    assignee_id: uuid.UUID | None = None,
    q: str | None = Query(None, max_length=200),
    sort: Literal["updated", "created", "priority"] = "updated",
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
) -> TicketPage:
    query = _filtered(user, scope, status_, type_, priority, service_id, assignee_id, q)
    total = await session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = await session.scalars(
        query.order_by(*SORTS[sort]).offset((page - 1) * page_size).limit(page_size)
    )
    prefix = _settings(request).ticket_prefix
    return TicketPage(
        items=[summary(t, prefix) for t in rows.unique()],
        total=total,
        page=page,
        page_size=page_size,
    )


class TicketCounts(BaseModel):
    mine_open: int
    team_open: int
    watching_open: int
    assigned_open: int
    unassigned_open: int


@router.get("/tickets/counts")
async def ticket_counts(user: CurrentUserDep, session: SessionDep) -> TicketCounts:
    """Badge counts for the navigation and home page."""
    is_open = Ticket.status.in_(svc.OPEN_STATUSES)
    visible = svc.visibility_clause(user)
    watched = Ticket.id.in_(select(Watcher.ticket_id).where(Watcher.user_id == user.id))
    team_clause = Ticket.team_id == user.team_id if user.team_id else false()
    return TicketCounts(
        mine_open=await svc.count_by(session, is_open & (Ticket.requester_id == user.id)),
        team_open=await svc.count_by(session, is_open & visible & team_clause),
        watching_open=await svc.count_by(session, is_open & watched),
        assigned_open=await svc.count_by(session, is_open & (Ticket.assignee_id == user.id)),
        unassigned_open=(
            await svc.count_by(session, is_open & Ticket.assignee_id.is_(None))
            if svc.is_team(user)
            else 0
        ),
    )


# --- create / read / update ------------------------------------------------------------------


class TicketCreate(BaseModel):
    type: str
    title: str = Field(min_length=3, max_length=200)
    description: str = Field("", max_length=20_000)
    priority: Priority = "P3"
    service_id: uuid.UUID | None = None
    fields: dict[str, Any] = Field(default_factory=dict)
    # the known-fix suggestion the requester saw before saying "I still need help"
    suggestion_id: int | None = None


@router.post("/tickets", status_code=status.HTTP_201_CREATED)
async def create_ticket(
    body: TicketCreate, request: Request, user: CurrentUserDep, session: SessionDep
) -> TicketDetail:
    try:
        ticket = await svc.create_ticket(
            session,
            user,
            _settings(request),
            type_key=body.type,
            title=body.title,
            description=body.description,
            priority=body.priority,
            service_id=body.service_id,
            values=body.fields,
            suggestion_id=body.suggestion_id,
        )
    except svc.TicketError as exc:
        raise _raise(exc) from exc
    return await detail(request, session, await _reload(session, ticket.id), user)


def _number(ref: str) -> int:
    number = svc.parse_ticket_ref(ref)
    if number is None:
        raise HTTPException(404, "ticket not found")
    return number


@router.get("/tickets/{ref}")
async def get_ticket(
    ref: str, request: Request, user: CurrentUserDep, session: SessionDep
) -> TicketDetail:
    ticket = await _load(session, _number(ref), user)
    return await detail(request, session, ticket, user)


class TicketUpdate(BaseModel):
    priority: Priority | None = None
    service_id: uuid.UUID | None = None


@router.patch("/tickets/{ref}")
async def update_ticket(
    ref: str, body: TicketUpdate, request: Request, user: CurrentUserDep, session: SessionDep
) -> TicketDetail:
    ticket = await _load(session, _number(ref), user)
    changes = model_dump_set(body)
    if changes.get("priority", "") is None:
        raise HTTPException(422, "priority can't be empty")
    try:
        await svc.update_ticket(session, ticket, user, changes)
    except svc.TicketError as exc:
        raise _raise(exc) from exc
    return await detail(request, session, await _reload(session, ticket.id), user)


class TransitionIn(BaseModel):
    to: Status
    resolution_category_id: uuid.UUID | None = None
    root_cause: str | None = Field(None, max_length=5_000)
    resolution_notes: str | None = Field(None, max_length=5_000)
    duplicate_of: str | None = Field(None, max_length=40)
    comment: str | None = Field(None, max_length=10_000)


@router.post("/tickets/{ref}/transition")
async def transition(
    ref: str, body: TransitionIn, request: Request, user: CurrentUserDep, session: SessionDep
) -> TicketDetail:
    ticket = await _load(session, _number(ref), user)
    try:
        await svc.change_status(
            session,
            ticket,
            user,
            _settings(request),
            to=body.to,
            resolution_category_id=body.resolution_category_id,
            root_cause=body.root_cause,
            resolution_notes=body.resolution_notes,
            duplicate_of=svc.parse_ticket_ref(body.duplicate_of) if body.duplicate_of else None,
            comment=body.comment,
        )
    except svc.TicketError as exc:
        raise _raise(exc) from exc
    return await detail(request, session, await _reload(session, ticket.id), user)


class AssignIn(BaseModel):
    assignee_id: uuid.UUID | None


@router.post("/tickets/{ref}/assign")
async def assign(
    ref: str, body: AssignIn, request: Request, user: CurrentUserDep, session: SessionDep
) -> TicketDetail:
    ticket = await _load(session, _number(ref), user)
    try:
        await svc.assign(session, ticket, user, _settings(request), body.assignee_id)
    except svc.TicketError as exc:
        raise _raise(exc) from exc
    return await detail(request, session, await _reload(session, ticket.id), user)


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=10_000)
    internal: bool = False


@router.post("/tickets/{ref}/comments", status_code=status.HTTP_201_CREATED)
async def add_comment(
    ref: str, body: CommentIn, request: Request, user: CurrentUserDep, session: SessionDep
) -> TicketDetail:
    if not body.body.strip():
        raise HTTPException(422, "comment is empty")
    ticket = await _load(session, _number(ref), user)
    try:
        await svc.add_comment(session, ticket, user, _settings(request), body.body, body.internal)
    except svc.TicketError as exc:
        raise _raise(exc) from exc
    return await detail(request, session, await _reload(session, ticket.id), user)


@router.delete("/tickets/{ref}/comments/{comment_id}")
async def remove_comment(
    ref: str, comment_id: uuid.UUID, request: Request, user: CurrentUserDep, session: SessionDep
) -> TicketDetail:
    """Take back a comment or an internal note."""
    ticket = await _load(session, _number(ref), user)
    try:
        await svc.remove_comment(session, ticket, user, _settings(request), comment_id)
    except svc.TicketError as exc:
        raise _raise(exc) from exc
    return await detail(request, session, await _reload(session, ticket.id), user)


class WatcherIn(BaseModel):
    user_id: uuid.UUID


@router.post("/tickets/{ref}/watchers")
async def add_watcher(
    ref: str, body: WatcherIn, request: Request, user: CurrentUserDep, session: SessionDep
) -> TicketDetail:
    ticket = await _load(session, _number(ref), user)
    try:
        await svc.set_watching(session, ticket, user, _settings(request), body.user_id, True)
    except svc.TicketError as exc:
        raise _raise(exc) from exc
    return await detail(request, session, await _reload(session, ticket.id), user)


@router.delete("/tickets/{ref}/watchers/{user_id}")
async def remove_watcher(
    ref: str, user_id: uuid.UUID, request: Request, user: CurrentUserDep, session: SessionDep
) -> TicketDetail:
    ticket = await _load(session, _number(ref), user)
    try:
        await svc.set_watching(session, ticket, user, _settings(request), user_id, False)
    except svc.TicketError as exc:
        raise _raise(exc) from exc
    return await detail(request, session, await _reload(session, ticket.id), user)


# --- Jira -------------------------------------------------------------------------------------


class JiraCreateIn(BaseModel):
    project: str = Field(min_length=1, max_length=40)
    issue_type: str = Field(min_length=1, max_length=80)


class JiraLinkIn(BaseModel):
    key: str = Field(min_length=1, max_length=300)


@router.post("/tickets/{ref}/jira")
async def jira_create(
    ref: str, body: JiraCreateIn, request: Request, user: CurrentUserDep, session: SessionDep
) -> TicketDetail:
    """Create a Jira issue from the ticket and link it."""
    ticket = await _load(session, _number(ref), user)
    try:
        await jira_tickets.create_issue(
            session, ticket, user, _settings(request), request.app.state.jira,
            project=body.project, issue_type=body.issue_type,
        )  # fmt: skip
    except svc.TicketError as exc:
        raise _raise(exc) from exc
    return await detail(request, session, await _reload(session, ticket.id), user)


@router.post("/tickets/{ref}/jira/link")
async def jira_link(
    ref: str, body: JiraLinkIn, request: Request, user: CurrentUserDep, session: SessionDep
) -> TicketDetail:
    """Link an existing Jira issue (key or browse URL)."""
    ticket = await _load(session, _number(ref), user)
    try:
        await jira_tickets.link_issue(session, ticket, user, request.app.state.jira, body.key)
    except svc.TicketError as exc:
        raise _raise(exc) from exc
    return await detail(request, session, await _reload(session, ticket.id), user)


@router.post("/tickets/{ref}/jira/refresh")
async def jira_refresh(
    ref: str, request: Request, user: CurrentUserDep, session: SessionDep
) -> TicketDetail:
    ticket = await _load(session, _number(ref), user)
    jira: JiraClient | None = request.app.state.jira
    if not svc.is_team(user) or jira is None or not ticket.jira_key:
        raise HTTPException(409, "nothing to refresh")
    try:
        await jira_tickets.refresh(session, ticket, jira)
    except Exception as exc:
        raise HTTPException(502, f"Jira: {exc}") from exc
    await session.commit()
    return await detail(request, session, await _reload(session, ticket.id), user)


@router.delete("/tickets/{ref}/jira")
async def jira_unlink(
    ref: str, request: Request, user: CurrentUserDep, session: SessionDep
) -> TicketDetail:
    ticket = await _load(session, _number(ref), user)
    try:
        await jira_tickets.unlink_issue(session, ticket, user, request.app.state.jira)
    except svc.TicketError as exc:
        raise _raise(exc) from exc
    return await detail(request, session, await _reload(session, ticket.id), user)


# --- attachments -------------------------------------------------------------------------------


def _safe_filename(name: str) -> str:
    base = PurePath(name.replace("\\", "/")).name.strip() or "file"
    cleaned = "".join(ch if ch.isalnum() or ch in "._- ()" else "_" for ch in base)
    return cleaned[:200]


@router.post("/tickets/{ref}/attachments", status_code=status.HTTP_201_CREATED)
async def upload_attachment(
    ref: str, file: UploadFile, request: Request, user: CurrentUserDep, session: SessionDep
) -> TicketDetail:
    settings = _settings(request)
    ticket = await _load(session, _number(ref), user)
    filename = _safe_filename(file.filename or "file")
    extension = PurePath(filename).suffix.lower()
    if filename.lower().endswith(".tar.gz"):
        extension = ".gz"
    content_type = ALLOWED_TYPES.get(extension)
    if content_type is None:
        allowed = ", ".join(sorted(ALLOWED_TYPES))
        raise HTTPException(
            415, f"files of type '{extension or 'none'}' aren't allowed ({allowed})"
        )

    limit = settings.max_attachment_mb * 1024 * 1024
    size = 0
    with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as buffer:
        while chunk := await file.read(64 * 1024):
            size += len(chunk)
            if size > limit:
                raise HTTPException(413, f"files can be at most {settings.max_attachment_mb} MB")
            buffer.write(chunk)
        if size == 0:
            raise HTTPException(422, "the file is empty")
        buffer.seek(0)
        attachment = Attachment(
            id=uuid.uuid4(),
            ticket_id=ticket.id,
            uploaded_by_id=user.id,
            filename=filename,
            content_type=content_type,
            size=size,
            storage_key="",
        )
        attachment.storage_key = f"tickets/{ticket.id}/{attachment.id}{extension}"
        storage: Storage = request.app.state.storage
        await storage.put(attachment.storage_key, buffer, content_type)  # type: ignore[arg-type]

    session.add(attachment)
    svc.record(session, ticket, user.id, "attachment_added", {"filename": filename, "size": size})
    await session.commit()
    return await detail(request, session, await _reload(session, ticket.id), user)


@router.delete("/tickets/{ref}/attachments/{attachment_id}")
async def remove_attachment(
    ref: str, attachment_id: uuid.UUID, request: Request, user: CurrentUserDep, session: SessionDep
) -> TicketDetail:
    """Take back a file: it's deleted from the storage too."""
    ticket = await _load(session, _number(ref), user)
    attachment = await session.get(Attachment, attachment_id, with_for_update={"of": Attachment})
    if attachment is None or attachment.ticket_id != ticket.id:
        raise HTTPException(404, "attachment not found")
    if not svc.can_remove(user, attachment.uploaded_by_id):
        raise HTTPException(403, "only the person who attached a file or an admin can remove it")
    await session.delete(attachment)
    svc.record(session, ticket, user.id, "attachment_removed", {"filename": attachment.filename})
    await session.flush()
    storage: Storage = request.app.state.storage
    try:  # before the commit: if this fails, the file stays listed and can be removed again
        await storage.delete(attachment.storage_key)
    except Exception as exc:
        log.exception("could not delete %s", attachment.storage_key)
        raise HTTPException(502, "the file couldn't be deleted; try again in a moment") from exc
    await session.commit()
    return await detail(request, session, await _reload(session, ticket.id), user)


@router.get("/attachments/{attachment_id}")
async def download_attachment(
    attachment_id: uuid.UUID,
    request: Request,
    user: CurrentUserDep,
    session: SessionDep,
    inline: bool = False,
) -> StreamingResponse:
    attachment = await session.get(Attachment, attachment_id)
    if attachment is None:
        raise HTTPException(404, "attachment not found")
    visible = await session.scalar(
        select(Ticket.id).where(Ticket.id == attachment.ticket_id, svc.visibility_clause(user))
    )
    if visible is None:
        raise HTTPException(404, "attachment not found")

    disposition = "inline" if inline and attachment.content_type in INLINE_TYPES else "attachment"
    storage: Storage = request.app.state.storage
    return StreamingResponse(
        storage.stream(attachment.storage_key),
        media_type=attachment.content_type,
        headers={
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(attachment.filename)}",
            "Content-Length": str(attachment.size),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )
