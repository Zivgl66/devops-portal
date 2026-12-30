"""Who hears about what. Every notification is an in-app row plus (if wanted) a queued email.

Both are written in the same transaction as the change they describe. The worker sends the email;
the API's NotificationHub pushes "something new" to open browsers via Postgres NOTIFY.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models import EmailOutbox, Notification, Ticket, User, Watcher
from app.services.emails import render, valid_address

CHANNEL = "portal_notifications"


@dataclass(frozen=True)
class Category:
    key: str
    label: str
    team_only: bool = False


CATEGORIES = [
    Category("new_ticket", "New tickets for the DevOps team", team_only=True),
    Category("assigned", "Tickets assigned to me", team_only=True),
    Category("sla", "SLA warnings and breaches", team_only=True),
    Category("comment", "Comments on my tickets and tickets I watch"),
    Category("status", "Status changes on my tickets and tickets I watch"),
]

KIND_CATEGORY = {
    "ticket_created": "new_ticket",
    "assigned": "assigned",
    "comment": "comment",
    "internal_note": "comment",
    "requester_replied": "comment",
    "watcher_added": "comment",
    "status": "status",
    "waiting_on_you": "status",
    "resolved": "status",
    "sla_warning": "sla",
    "sla_breach": "sla",
    "jira": "status",
    "kb_draft": "assigned",
    "agent_done": "assigned",
}


def wants_email(user: User, kind: str) -> bool:
    category = KIND_CATEGORY.get(kind, "status")
    return bool((user.email_prefs or {}).get(category, True))


def ticket_url(settings: Settings, ticket: Ticket) -> str:
    return f"{settings.public_url.rstrip('/')}/tickets/{settings.ticket_prefix}-{ticket.number}"


def key_of(settings: Settings, ticket: Ticket) -> str:
    return f"{settings.ticket_prefix}-{ticket.number}"


def excerpt(text: str | None, limit: int = 400) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


# --- who --------------------------------------------------------------------------------------


async def team_members(session: AsyncSession) -> list[User]:
    rows = await session.scalars(
        select(User).where(User.is_active, User.role.in_(("contributor", "admin")))
    )
    return list(rows.unique())


async def admins(session: AsyncSession) -> list[User]:
    rows = await session.scalars(select(User).where(User.is_active, User.role == "admin"))
    return list(rows.unique())


async def watchers(session: AsyncSession, ticket: Ticket) -> list[User]:
    rows = await session.scalars(
        select(User).join(Watcher, Watcher.user_id == User.id).where(Watcher.ticket_id == ticket.id)
    )
    return list(rows.unique())


async def people_following(session: AsyncSession, ticket: Ticket) -> list[User]:
    """The requester, the assignee and every watcher."""
    people = [ticket.requester, *(await watchers(session, ticket))]
    if ticket.assignee:
        people.append(ticket.assignee)
    return people


# --- take back --------------------------------------------------------------------------------


async def unquote(
    session: AsyncSession, settings: Settings, ticket: Ticket, text: str, written_at: datetime
) -> None:
    """Someone took back a comment. Take it out of the bells that quote it, and drop emails with it
    that haven't gone out yet. The notifications were written together with the comment."""
    first_line = text.split("\n", 1)[0][:200]
    window = (written_at - timedelta(seconds=10), written_at + timedelta(seconds=10))
    readers = await session.scalars(
        update(Notification)
        .where(
            Notification.ticket_id == ticket.id,
            Notification.created_at.between(*window),
            Notification.body.contains(first_line, autoescape=True),
        )
        .values(body="(removed)")
        .returning(Notification.user_id)
        .execution_options(synchronize_session=False)
    )
    for user_id in set(readers):  # open pages load the bell again
        await session.execute(select(func.pg_notify(CHANNEL, str(user_id))))
    waiting = (
        select(EmailOutbox.id)
        .where(
            EmailOutbox.sent_at.is_(None),
            EmailOutbox.created_at.between(*window),
            EmailOutbox.text_body.contains(first_line, autoescape=True),
            EmailOutbox.text_body.contains(f"{ticket_url(settings, ticket)}\n", autoescape=True),
        )
        .with_for_update(skip_locked=True)  # one that's being sent right now can't be stopped
    )
    await session.execute(
        delete(EmailOutbox)
        .where(EmailOutbox.id.in_(waiting))
        .execution_options(synchronize_session=False)
    )


# --- send -------------------------------------------------------------------------------------


async def notify(
    session: AsyncSession,
    settings: Settings,
    recipients: Iterable[User | None],
    *,
    ticket: Ticket,
    kind: str,
    title: str,
    body: str = "",
    actor_id: object = None,
    team_inbox: bool = False,
) -> list[User]:
    """Queue one notification per person (never the actor). Returns who got one.

    team_inbox: email the shared PORTAL_NOTIFY_TEAM_EMAIL once instead of each person.
    """
    url = ticket_url(settings, ticket)
    text, html = render(heading=title, body=body, url=url)
    use_inbox = team_inbox and valid_address(settings.notify_team_email)
    sent: list[User] = []
    seen: set[object] = set()
    for user in recipients:
        if user is None or user.id == actor_id or user.id in seen or not user.is_active:
            continue
        seen.add(user.id)
        sent.append(user)
        session.add(
            Notification(user_id=user.id, ticket_id=ticket.id, kind=kind, title=title, body=body)
        )
        if not use_inbox and wants_email(user, kind) and valid_address(user.email):
            session.add(
                EmailOutbox(
                    to_address=user.email,
                    subject=title,
                    text_body=text,
                    html_body=html,
                    kind=kind,
                )
            )
    if use_inbox:
        session.add(
            EmailOutbox(
                to_address=settings.notify_team_email,
                subject=title,
                text_body=text,
                html_body=html,
                kind=kind,
            )
        )
    for user in sent:  # delivered to listening API processes when the transaction commits
        await session.execute(select(func.pg_notify(CHANNEL, str(user.id))))
    return sent
