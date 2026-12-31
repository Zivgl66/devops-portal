"""Ticket rules: visibility, the workflow, assignment, comments and the timeline."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import ColumnElement, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import CurrentUser
from app.auth.principal import Role
from app.config import Settings
from app.forms import FormValidationError, clean_values, parse_fields
from app.models import (
    AiSuggestion,
    Comment,
    FormVersion,
    KbEntry,
    ResolutionCategory,
    Service,
    Ticket,
    TicketEvent,
    TicketType,
    User,
    Watcher,
)
from app.services import sla
from app.services.notify import (
    excerpt,
    key_of,
    notify,
    people_following,
    team_members,
    unquote,
    watchers,
)

OPEN_STATUSES = ("new", "triaged", "in_progress", "waiting_on_user")
DONE_STATUSES = ("resolved", "closed", "rejected", "duplicate")

# What the DevOps team (Contributors and Admins) may move a ticket to, from each status.
TEAM_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "new": ("triaged", "in_progress", "waiting_on_user", "resolved", "rejected", "duplicate"),
    "triaged": ("in_progress", "waiting_on_user", "resolved", "rejected", "duplicate"),
    "in_progress": ("triaged", "waiting_on_user", "resolved", "rejected", "duplicate"),
    "waiting_on_user": ("in_progress", "resolved", "rejected"),
    "resolved": ("closed", "in_progress"),
    "closed": ("in_progress",),
    "rejected": ("triaged",),
    "duplicate": ("triaged",),
}
# What the person who opened the ticket may do: confirm a fix, or say it's still broken.
REQUESTER_TRANSITIONS: dict[str, tuple[str, ...]] = {"resolved": ("closed", "in_progress")}

STATUS_LABEL = {
    "new": "New",
    "triaged": "Triaged",
    "in_progress": "In progress",
    "waiting_on_user": "Waiting on requester",
    "resolved": "Resolved",
    "closed": "Closed",
    "rejected": "Rejected",
    "duplicate": "Duplicate",
}


class TicketError(Exception):
    def __init__(self, status_code: int, message: str, extra: dict[str, Any] | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.extra = extra or {}


def is_team(user: CurrentUser) -> bool:
    return user.role.at_least(Role.CONTRIBUTOR)


def ticket_key(prefix: str, number: int) -> str:
    return f"{prefix}-{number}"


def parse_ticket_ref(ref: str) -> int | None:
    """'1042', 'OPS-1042' or 'ops-1042' -> 1042."""
    tail = ref.rsplit("-", 1)[-1]
    return int(tail) if tail.isdigit() else None


# --- visibility --------------------------------------------------------------------------


def visibility_clause(user: CurrentUser) -> ColumnElement[bool]:
    """Users see their own tickets, their team's, and ones they watch. The team sees all."""
    if is_team(user):
        return true()
    conditions: list[ColumnElement[bool]] = [
        Ticket.requester_id == user.id,
        Ticket.id.in_(select(Watcher.ticket_id).where(Watcher.user_id == user.id)),
    ]
    if user.team_id is not None:
        conditions.append(Ticket.team_id == user.team_id)
    return or_(*conditions)


async def get_visible_ticket(session: AsyncSession, number: int, user: CurrentUser) -> Ticket:
    ticket = await session.scalar(
        select(Ticket).where(Ticket.number == number, visibility_clause(user))
    )
    if ticket is None:  # 404 rather than 403: don't reveal that the ticket exists
        raise TicketError(404, "ticket not found")
    return ticket


def allowed_transitions(ticket: Ticket, user: CurrentUser) -> list[str]:
    if is_team(user):
        return list(TEAM_TRANSITIONS.get(ticket.status, ()))
    if ticket.requester_id == user.id:
        return list(REQUESTER_TRANSITIONS.get(ticket.status, ()))
    return []


# --- timeline ----------------------------------------------------------------------------


def record(
    session: AsyncSession,
    ticket: Ticket,
    actor_id: uuid.UUID | None,
    type_: str,
    data: dict[str, Any] | None = None,
    *,
    internal: bool = False,
    touch: bool = True,
) -> None:
    """Add a timeline event. `touch=False` for bookkeeping that shouldn't count as activity."""
    session.add(
        TicketEvent(
            ticket_id=ticket.id, actor_id=actor_id, type=type_, data=data or {}, internal=internal
        )
    )
    if touch:
        ticket.updated_at = datetime.now(UTC)


def _mark_first_response(ticket: Ticket, user: CurrentUser) -> None:
    """The first visible move by the DevOps team: the start of 'time to first response'."""
    if ticket.first_response_at is None and is_team(user) and user.id != ticket.requester_id:
        ticket.first_response_at = datetime.now(UTC)


# --- create ------------------------------------------------------------------------------


async def current_form(session: AsyncSession, ticket_type_id: uuid.UUID) -> FormVersion:
    form = await session.scalar(
        select(FormVersion)
        .where(FormVersion.ticket_type_id == ticket_type_id)
        .order_by(FormVersion.version.desc())
        .limit(1)
    )
    if form is None:
        raise TicketError(500, "ticket type has no form")
    return form


async def create_ticket(
    session: AsyncSession,
    user: CurrentUser,
    settings: Settings,
    *,
    type_key: str,
    title: str,
    description: str,
    priority: str,
    service_id: uuid.UUID | None,
    values: dict[str, Any],
    suggestion_id: int | None = None,
) -> Ticket:
    ticket_type = await session.scalar(
        select(TicketType).where(TicketType.key == type_key, TicketType.is_active)
    )
    if ticket_type is None:
        raise TicketError(422, "unknown ticket type")
    form = await current_form(session, ticket_type.id)
    try:
        fields = clean_values(parse_fields(form.fields), values)
    except FormValidationError as exc:
        raise TicketError(422, "some fields need attention", {"fields": exc.errors}) from exc

    if service_id is not None:
        service = await session.get(Service, service_id)
        if service is None or not service.is_active:
            raise TicketError(422, "unknown service", {"fields": {"service_id": "unknown"}})

    default_assignee = ticket_type.default_assignee
    if default_assignee is not None and not default_assignee.is_active:
        default_assignee = None

    ticket = Ticket(
        ticket_type_id=ticket_type.id,
        form_version_id=form.id,
        title=title.strip(),
        description=description.strip(),
        fields=fields,
        status="new",
        priority=priority,
        requester_id=user.id,
        team_id=user.team_id,
        service_id=service_id,
        assignee_id=default_assignee.id if default_assignee else None,
    )
    session.add(ticket)
    await session.flush()  # assigns id, number and created_at
    await sla.apply_policy(session, ticket)
    record(session, ticket, user.id, "created", {"type": ticket_type.name, "priority": priority})
    if suggestion_id is not None:
        await _attach_suggestion(session, ticket, user, suggestion_id)

    key = key_of(settings, ticket)
    team = f" ({user.team_name})" if user.team_name else ""
    await notify(
        session,
        settings,
        await team_members(session),
        ticket=ticket,
        kind="ticket_created",
        title=f"New {priority} ticket {key}: {ticket.title}",
        body=f'{user.name}{team} opened a "{ticket_type.name}" request.'
        + (f"\n\n{excerpt(ticket.description)}" if ticket.description else ""),
        actor_id=user.id,
        team_inbox=True,
    )
    if default_assignee is not None:
        record(
            session,
            ticket,
            None,
            "assigned",
            {"from": None, "to": default_assignee.display_name, "auto": True},
        )
        await notify(
            session,
            settings,
            [default_assignee],
            ticket=ticket,
            kind="assigned",
            title=f"{key} is assigned to you: {ticket.title}",
            body=f"Priority {priority} · opened by {user.name}",
            actor_id=user.id,
        )
    from app.agent.runner import maybe_auto_run  # the agent imports this module

    await maybe_auto_run(session, ticket)
    await session.commit()
    await session.refresh(ticket)
    return ticket


async def _attach_suggestion(
    session: AsyncSession, ticket: Ticket, user: CurrentUser, suggestion_id: int
) -> None:
    """The requester saw known fixes and said "I still need help": show the team what they saw."""
    suggestion = await session.get(AiSuggestion, suggestion_id)
    if suggestion is None or suggestion.user_id != user.id or suggestion.ticket_id is not None:
        return
    suggestion.outcome = "escalated"
    suggestion.ticket_id = ticket.id
    suggestion.decided_at = suggestion.decided_at or datetime.now(UTC)
    ids = [uuid.UUID(i) for i in suggestion.entry_ids]
    entries = (await session.scalars(select(KbEntry).where(KbEntry.id.in_(ids)))).unique().all()
    shown = [
        {"title": e.title, "ticket": e.ticket.number if e.ticket else None}
        for e in sorted(entries, key=lambda e: ids.index(e.id))
    ]
    record(session, ticket, user.id, "ai_suggestion", {"entries": shown}, internal=True,
           touch=False)  # fmt: skip


async def queue_kb_draft(session: AsyncSession, ticket: Ticket) -> None:
    """A resolved ticket gets a knowledge-base summary drafted by the worker (unless an approved
    one exists already). Re-resolving after a reopen drafts again."""
    entry = await session.scalar(select(KbEntry).where(KbEntry.ticket_id == ticket.id))
    if entry is None:
        session.add(KbEntry(ticket_id=ticket.id, status="pending"))
    elif entry.status != "approved":
        entry.status, entry.attempts, entry.last_error = "pending", 0, None


# --- workflow ----------------------------------------------------------------------------


async def change_status(
    session: AsyncSession,
    ticket: Ticket,
    user: CurrentUser,
    settings: Settings,
    *,
    to: str,
    resolution_category_id: uuid.UUID | None = None,
    root_cause: str | None = None,
    resolution_notes: str | None = None,
    duplicate_of: int | None = None,
    comment: str | None = None,
) -> None:
    old = ticket.status
    if to not in allowed_transitions(ticket, user):
        raise TicketError(409, f"a ticket that is {old.replace('_', ' ')} can't move to {to}")
    comment = (comment or "").strip() or None
    now = datetime.now(UTC)
    data: dict[str, Any] = {"from": old, "to": to}

    if to == "resolved":
        category = (
            await session.get(ResolutionCategory, resolution_category_id)
            if resolution_category_id
            else None
        )
        errors = {}
        if category is None or not category.is_active:
            errors["resolution_category_id"] = "pick a resolution category"
        if not (root_cause or "").strip():
            errors["root_cause"] = "describe the root cause"
        if errors:
            raise TicketError(
                422, "resolving needs a category and a root cause", {"fields": errors}
            )
        assert category is not None and root_cause is not None
        ticket.resolution_category_id = category.id
        ticket.root_cause = root_cause.strip()
        ticket.resolution_notes = (resolution_notes or "").strip() or None
        ticket.resolved_at = now
        await queue_kb_draft(session, ticket)
        data["category"] = category.name
        if ticket.resolution_notes:
            data["notes"] = ticket.resolution_notes
    elif to == "rejected":
        if not comment:
            raise TicketError(
                422, "say why the ticket is rejected", {"fields": {"comment": "required"}}
            )
    elif to == "duplicate":
        target = (
            await session.scalar(select(Ticket).where(Ticket.number == duplicate_of))
            if duplicate_of
            else None
        )
        if target is None or target.id == ticket.id:
            raise TicketError(
                422, "name the ticket this duplicates", {"fields": {"duplicate_of": "not found"}}
            )
        ticket.duplicate_of_id = target.id
        data["duplicate_of"] = ticket_key(settings.ticket_prefix, target.number)
    elif to == "closed":
        ticket.closed_at = now

    if to in OPEN_STATUSES and old in DONE_STATUSES:  # reopened
        if not is_team(user) and not comment:
            raise TicketError(
                422, "tell the team what's still wrong", {"fields": {"comment": "required"}}
            )
        ticket.resolved_at = ticket.closed_at = None
        ticket.resolution_category_id = ticket.duplicate_of_id = None
        ticket.root_cause = ticket.resolution_notes = None
        data["reopened"] = True

    # the SLA clocks stop while the team waits for the requester
    if to == "waiting_on_user":
        sla.pause(ticket, now)
    elif old == "waiting_on_user":
        sla.resume(ticket, now)

    ticket.status = to
    record(session, ticket, user.id, "status_changed", data)
    if to == "resolved":
        record(session, ticket, user.id, "root_cause", {"text": ticket.root_cause}, internal=True)
    if to == "in_progress" and ticket.assignee_id is None and is_team(user):
        ticket.assignee_id = user.id
        record(session, ticket, user.id, "assigned", {"from": None, "to": user.name})
    if comment:
        session.add(Comment(ticket_id=ticket.id, author_id=user.id, body=comment, internal=False))
    _mark_first_response(ticket, user)

    key = key_of(settings, ticket)
    followers = await people_following(session, ticket)
    others = [p for p in followers if p.id != ticket.requester_id]
    if to == "waiting_on_user":
        await notify(
            session,
            settings,
            [ticket.requester],
            ticket=ticket,
            kind="waiting_on_you",
            title=f"The DevOps team needs your input on {key}",
            body=comment or ticket.title,
            actor_id=user.id,
        )
    elif to == "resolved":
        await notify(
            session,
            settings,
            [ticket.requester],
            ticket=ticket,
            kind="resolved",
            title=f"{key} was resolved. Please confirm the fix",
            body=ticket.resolution_notes or ticket.title,
            actor_id=user.id,
        )
    else:
        others = followers
    await notify(
        session,
        settings,
        others,
        ticket=ticket,
        kind="status",
        title=f"{key} is now {STATUS_LABEL[to]}",
        body=f"{ticket.title}" + (f"\n\n{user.name}: {excerpt(comment)}" if comment else ""),
        actor_id=user.id,
    )
    await session.commit()


async def assign(
    session: AsyncSession,
    ticket: Ticket,
    user: CurrentUser,
    settings: Settings,
    assignee_id: uuid.UUID | None,
) -> None:
    """Admins assign anyone on the team; Contributors take or release tickets themselves."""
    if not is_team(user):
        raise TicketError(403, "only the DevOps team can assign tickets")
    if assignee_id == ticket.assignee_id:
        return
    if user.role != Role.ADMIN:
        if assignee_id not in (None, user.id):
            raise TicketError(403, "contributors can only take tickets themselves")
        if assignee_id is None and ticket.assignee_id != user.id:
            raise TicketError(403, "contributors can only release their own tickets")

    new_assignee = None
    if assignee_id is not None:
        new_assignee = await session.get(User, assignee_id)
        if (
            new_assignee is None
            or not new_assignee.is_active
            or new_assignee.role not in (Role.CONTRIBUTOR.value, Role.ADMIN.value)
        ):
            raise TicketError(422, "tickets can only be assigned to the DevOps team")

    old_name = ticket.assignee.display_name if ticket.assignee else None
    ticket.assignee_id = assignee_id
    record(
        session,
        ticket,
        user.id,
        "assigned",
        {"from": old_name, "to": new_assignee.display_name if new_assignee else None},
    )
    _mark_first_response(ticket, user)
    if new_assignee is not None:
        await notify(
            session,
            settings,
            [new_assignee],
            ticket=ticket,
            kind="assigned",
            title=f"{key_of(settings, ticket)} is assigned to you: {ticket.title}",
            body=f"Priority {ticket.priority} · assigned by {user.name}",
            actor_id=user.id,
        )
    await session.commit()


async def update_ticket(
    session: AsyncSession, ticket: Ticket, user: CurrentUser, changes: dict[str, Any]
) -> None:
    """Team-only edits: priority and service."""
    if not is_team(user):
        raise TicketError(403, "only the DevOps team can change priority or service")
    if "priority" in changes and changes["priority"] != ticket.priority:
        record(
            session,
            ticket,
            user.id,
            "priority_changed",
            {"from": ticket.priority, "to": changes["priority"]},
        )
        ticket.priority = changes["priority"]
        await sla.apply_policy(session, ticket)
    if "service_id" in changes and changes["service_id"] != ticket.service_id:
        service = None
        if changes["service_id"] is not None:
            service = await session.get(Service, changes["service_id"])
            if service is None:
                raise TicketError(422, "unknown service")
        record(
            session,
            ticket,
            user.id,
            "service_changed",
            {
                "from": ticket.service.name if ticket.service else None,
                "to": service.name if service else None,
            },
        )
        ticket.service_id = service.id if service else None
    await session.commit()


async def add_comment(
    session: AsyncSession,
    ticket: Ticket,
    user: CurrentUser,
    settings: Settings,
    body: str,
    internal: bool,
) -> Comment:
    if internal and not is_team(user):
        raise TicketError(403, "only the DevOps team can write internal notes")
    body = body.strip()
    comment = Comment(ticket_id=ticket.id, author_id=user.id, body=body, internal=internal)
    session.add(comment)
    ticket.updated_at = datetime.now(UTC)
    key = key_of(settings, ticket)

    if internal:
        team_watchers = [
            w for w in await watchers(session, ticket) if w.role in ("contributor", "admin")
        ]
        await notify(
            session,
            settings,
            [ticket.assignee, *team_watchers],
            ticket=ticket,
            kind="internal_note",
            title=f"{user.name} added an internal note on {key}",
            body=excerpt(body),
            actor_id=user.id,
        )
    else:
        _mark_first_response(ticket, user)
        skip: set[uuid.UUID] = set()
        # The requester answered the team's question: hand the ticket back to the team.
        if ticket.status == "waiting_on_user" and user.id == ticket.requester_id:
            to = "in_progress" if ticket.assignee_id else "triaged"
            record(
                session,
                ticket,
                user.id,
                "status_changed",
                {"from": ticket.status, "to": to, "auto": "requester replied"},
            )
            sla.resume(ticket, datetime.now(UTC))
            ticket.status = to
            handlers = [ticket.assignee] if ticket.assignee else await team_members(session)
            notified = await notify(
                session,
                settings,
                handlers,
                ticket=ticket,
                kind="requester_replied",
                title=f"{user.name} replied on {key}",
                body=excerpt(body),
                actor_id=user.id,
            )
            skip = {u.id for u in notified}
        await notify(
            session,
            settings,
            [p for p in await people_following(session, ticket) if p.id not in skip],
            ticket=ticket,
            kind="comment",
            title=f"{user.name} commented on {key}",
            body=excerpt(body),
            actor_id=user.id,
        )
    await session.commit()
    await session.refresh(comment)
    return comment


def can_remove(user: CurrentUser, posted_by: uuid.UUID | None) -> bool:
    """Taking back a comment or file: whoever posted it, and Admins."""
    return user.id == posted_by or user.role.at_least(Role.ADMIN)


async def remove_comment(
    session: AsyncSession,
    ticket: Ticket,
    user: CurrentUser,
    settings: Settings,
    comment_id: uuid.UUID,
) -> None:
    """For something posted by mistake, such as a password. The timeline keeps a note that
    a comment was removed, but not its text."""
    # locked: if two people remove it at once, the second is told that it's gone
    comment = await session.get(Comment, comment_id, with_for_update={"of": Comment})
    hidden = comment is not None and comment.internal and not is_team(user)
    if comment is None or comment.ticket_id != ticket.id or hidden:
        raise TicketError(404, "comment not found")
    if not can_remove(user, comment.author_id):
        raise TicketError(403, "only its author or an admin can remove a comment")
    await unquote(session, settings, ticket, comment.body, comment.created_at)
    author = comment.author.display_name if comment.author else None
    await session.delete(comment)
    record(
        session, ticket, user.id, "comment_removed", {"author": author}, internal=comment.internal
    )
    await session.commit()


async def set_watching(
    session: AsyncSession,
    ticket: Ticket,
    user: CurrentUser,
    settings: Settings,
    watcher_id: uuid.UUID,
    watching: bool,
) -> None:
    """Anyone who sees a ticket can (un)watch it; the requester and the team can add others."""
    if watcher_id != user.id and not (is_team(user) or ticket.requester_id == user.id):
        raise TicketError(403, "only the requester or the DevOps team can add other watchers")
    target = await session.get(User, watcher_id)
    if target is None or not target.is_active:
        raise TicketError(422, "unknown user")
    existing = await session.get(Watcher, (ticket.id, watcher_id))
    if watching and existing is None:
        session.add(Watcher(ticket_id=ticket.id, user_id=watcher_id))
        record(session, ticket, user.id, "watcher_added", {"user": target.display_name})
        await notify(
            session,
            settings,
            [target],
            ticket=ticket,
            kind="watcher_added",
            title=f"{user.name} added you to {key_of(settings, ticket)}",
            body=ticket.title,
            actor_id=user.id,
        )
    elif not watching and existing is not None:
        await session.delete(existing)
        record(session, ticket, user.id, "watcher_removed", {"user": target.display_name})
    await session.commit()


async def count_by(session: AsyncSession, clause: ColumnElement[bool]) -> int:
    return await session.scalar(select(func.count()).select_from(Ticket).where(clause)) or 0
